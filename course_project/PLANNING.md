# A 部分 · 需求理解与自主规划

在 Windows 仓库根目录运行 `powershell -ExecutionPolicy Bypass -File .\course_project\start-plan.ps1`，打开 http://127.0.0.1:8013/plan 。首次需 uv 和 Python 3.12。独立入口沿用现有后端，原编辑器的默认演示模式保持不变。

密钥按进程环境变量 DEEPSEEK_API_KEY、当前用户 DPAPI 加密文件 ~/.simplecad-deepseek.enc、隐藏输入的顺序读取。勿把密钥写进仓库。除单独的标准长方体尺寸表达式外，提交的文字、上一版设计及本轮图片会发给 DeepSeek，按调用计费。请勿上传保密图纸。默认 deepseek-flash，DEEPSEEK_MODEL 可覆盖，图文测试需支持视觉的模型。

## 演示与组内对接

1. 输入“做一块长12cm宽60mm的长方体板”。系统应询问厚度。回复“厚度为8mm，其他不变”，确认 120 × 60 × 8 后生成，下载 STEP 和 STL。
2. 点击新任务，输入“100×60×10毫米底板，在顶面四角各开一个直径6mm通孔，孔心距相邻两边均10mm”。检查底板、切除、数量、定位和顺序。当前 v1 CAD 只接收单个原点长方体，复杂规划不得直接拿底板替代成品。
3. POST /api/v1/plan 传 JSON，prompt 必填，image 可选 PNG/JPEG data URL（页面上限 4 MiB），previous 可选上一轮返回的 design。换任务时清除 previous。图片不自动重传，需要复读原图时重新选图。
4. clarify 时展示 design.questions，等待回复。planned 时 B 可读取 design.features 的有序 operation、dimensions、position、source，解析基准与朝向后接入建模。ready 时页面确认后将 spec 发给 /api/v1/rebuild。C 可用设计尺寸、数量、位置约束对比实际几何。steps 是待执行计划，不能作为工具执行成功证据。position 为自然语言，复杂定位需 B 解释。模型提取可能遗漏特征，需核对原图。
5. 原 /api/v1/generate 在 real 且已配置密钥时自动解析文字。缺条件或结构超出执行器能力返回 422。mock 继续使用固定样例。规划接口不执行模型生成的代码。

## 测试记录

- 离线回归运行 `.venv-plan\Scripts\python.exe -m pytest course_project/tests -q`。测试含接口替身和真实 SCA 导出。
- 真实图文复测在启动命令末尾加 `-Verify`，会调用付费接口。脚本合成两张简化尺寸图，同一句“按图生成矩形板，单位mm”，从 SCA 导出 STEP 再用内置 OCCT 读回包围盒。实测分别为 120 × 60 × 8、160 × 60 × 8 mm。单次输入 560、输出 42 Token，各一次调用，规划耗时分别 2469、1938 ms。临时文件测试结束后清理。未覆盖复杂三视图。
- 上述多轮案例真实调用两轮分别为输入/输出 331/52、398/42 Token。四孔板首次调用失败，重测成功；已针对网络和格式错误加入最多一次重试，单次 HTTP 超时参数 45 秒。用量统计只含收到 usage 的响应。
- 标准输入“矩形板 12×6×0.8 cm”走本地解析，模型 Token 为 0。其余请求只传结构化上一版，不回放聊天。尚无同模型同环境多轮优化前后耗时对照，不据此申报 Infra 分数。
