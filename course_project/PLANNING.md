# A 部分 · 需求理解、规划与图文建模

## 快速演示

在 Windows 仓库根目录运行以下命令，打开 [规划页](http://127.0.0.1:8013/plan)。独立启动脚本用 uv 创建 Python 3.12 的 .venv-plan，读取项目锁定的依赖。公共编辑器的启动方式不变。

```powershell
pwsh -NoProfile -File .\course_project\start-plan.ps1
```

密钥按进程环境变量 DEEPSEEK_API_KEY、当前 Windows 用户加密文件 ~/.simplecad-deepseek.enc、隐藏输入的顺序读取。使用默认 deepseek-flash。改变 DEEPSEEK_MODEL 时请确认其支持视觉。提交未被本地完整识别的需求、上一版设计和本轮图片会调用付费接口。请勿提交敏感图纸、将密钥写入仓库或将此未鉴权服务暴露到公网。

| 步骤 | 提交内容 | 核对项 |
| --- | --- | --- |
| 1 | 矩形板长16厘米宽100毫米，四角开直径8通孔 | 询问板厚和边距，不能生成 |
| 2 | 厚度12 | 保留长宽及孔径，仍缺边距 |
| 3 | 边距15 | 查看俯视图并生成。STEP 160 × 100 × 12，孔心 X 为 ±65、Y 为 ±35 |
| 4 | 增加中心直径20通孔 | 变成五孔，原四孔不变 |
| 5 | 孔径改为10 | 有两组孔，先确认修改对象 |
| 6 | 四角孔径改为10 | 中心孔直径仍为20 |
| 7 | 厚度改为16，其他不变 | 孔随板厚贯穿。可切回旧版本下载此前的结果 |
| 8 | 删除中心孔 | 回到四孔，保留新板厚与新孔径 |

点击新任务清空当前页。如需留档，先导出会话记录。记录含需求文字、版本关系、规划结果、模型链接和用量，不含原图。已生成的文件保存在服务端输出目录，页面刷新后需使用已保存的链接或参数。

## 图文测试

```powershell
# 生成两张演示图片，无需 API
.venv-plan\Scripts\python.exe -m course_project.verify_plan --fixtures course_project/outputs/fixtures
# 在临时目录自动生成图纸、调用视觉模型、导出并回读 STEP。正常调用两次，单次最多重试一次
pwsh -NoProfile -File .\course_project\start-plan.ps1 -Verify
```

分别新建任务上传 plate-1.png、plate-2.png，使用同一句“按图建模，只把板厚改为10mm，其他以标注为准。” 原图厚度都是 8 mm。真实联调结果如下，尺寸取自 STEP 回读。两次都未在文字中提供孔数、孔径和孔心边距。

| 输入 | 外形 mm | 实测孔径和孔心 mm | 输入 / 输出 Token | 规划耗时 |
| --- | --- | --- | --- | --- |
| plate-1 | 120 × 80 × 10 | 4 × Ø8，X ±45，Y ±25 | 771 / 87 | 2235 ms |
| plate-2 | 160 × 80 × 10 | 4 × Ø12，X ±65，Y ±25 | 771 / 87 | 2141 ms |

另测圆盘外径100、厚12、中心通孔直径30、分度圆直径74、六个均布通孔直径8、首孔在 +X。回读得到七个孔，首个均布孔中心 (37, 0)。图纸长度120与文字140冲突且未指定覆盖关系时，实际返回追问。视觉输出有波动，上述为合成尺寸图实测，复杂多视图、尺寸公差和装配体还需单独验证。

## 接口和交接

1. POST /api/v1/plan 接收 prompt 必填、image 可选 PNG/JPEG data URL（页面限 4 MiB）、previous 可选上一轮返回的 design。继续对话发送结构化参数，不发送整段聊天和旧图。需复读时重新上传。识别规则要求完整匹配，剩余未知内容转交模型。服务端以 AI_MODE=real 运行。
2. design.features 按依赖排序。operation 为操作，dimensions 为数字，默认 mm，count 为数量，angle 为相对 +X 轴逆时针角度。position 对可执行孔使用布局加孔型，例如 corners:through。source 表示 text、image 或 both。changes 按特征名比较，重命名会显示为移除和新增。
3. status 为 clarify 时先处理 design.questions。为兼容旧接口，ready 表示可把 spec 交给原 /rebuild 的长方体，planned 表示其他规划。**是否能在规划页执行看 program 是否非空**。B 可使用完整 design 接手其他结构，C 可对照 program 的绝对孔位和回读报告。复杂自由描述位置未自动求解。
4. POST /api/v1/plan/build 只提交上一步确认的 design，要求 CAD_MODE=real。服务端重新推导孔位，不信任客户端的 program。支持底面中心为原点的单个长方体或圆柱，顶面中心孔、矩形四角孔和圆周均布孔，可组合通孔与盲孔。最多 32 个圆孔。多实体、任意侧孔、槽和倒角等保留规划，不在这个入口执行。
5. 通过 SCA 创建实体与切削体并做布尔差。STEP 回读核对单实体有效性、外形、体积、圆柱壁数量、中心、直径和 Z 范围。位置及尺寸比较使用 0.001 mm 容差。回读核对的是已确认设计，仍需人工核对图纸提取是否准确。成功后 files 提供 step、stl、design 和 report。报告含 SCA 版本和构造调用参数。
6. 调整下载的设计 JSON 后可离线重建，不需要 API。修改主体厚度可联动贯穿深度，四角孔坐标随长宽和边距变化。盲孔 depth 固定，从顶面向下。

```powershell
.venv-plan\Scripts\python.exe -m course_project.plan_runner .\design.json
.venv-plan\Scripts\python.exe -m pytest course_project/tests -q
```

## 性能对照

同机 Python 3.12.7、SCA 2.3.0.post1、deepseek-flash，提示“创建一块长186mm、宽114mm、厚17mm的底板。” 使用相同的 generate_model 和 STEP 外形回读，计时从解析开始到回读校验结束，不含 Python 启动与网页操作。六次外形均为 186 × 114 × 17 mm。

| 版本 | 每次输入 / 输出 Token | 三次耗时 ms | 中位数 ms |
| --- | --- | --- | --- |
| 2164416 | 335 / 41 | 2513、2135、2016 | 2135 |
| 本地完整匹配 | 0 / 0 | 89、60、58 | 60 |

复测使用 `.venv-plan\Scripts\python.exe -m course_project.benchmark_plan`。对照旧版时将 benchmark_plan.py 复制到 2164416 的独立检出目录下的 course_project，使用同一解释器并提供 DEEPSEEK_API_KEY，旧版调用付费模型。单一规则命中的结果不代表所有输入。网络、模型版本和冷启动会影响延迟。
