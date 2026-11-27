# MWM：艺术家纹理采风实验

目标：检验“环境状态 + 艺术家的目标、偏好与观察历史 + 候选动作推演”能否支持从广阔场景中搜寻可用纹理。

当前已完成一次真实 API 验证：使用 `gpt-6-luna` 对官方 `demo_1` 分别运行 Direct 与 MENTIS，两者均选对 A；共 13 次模型调用、36,665 tokens（输入 26,462，输出 10,203）。见[归档运行汇总](reproduction/runs/official_20261127T044207Z_5f70adf1/summary.json)。主要错误信念链条正确，次要指控分支仍存在未经确认可听见就更新他人心理的过度推断。**当前结果仅覆盖一个文本示例，尚未验证纹理任务或真实艺术家行为模拟，也未证明 MWM 优于 Direct。**

## 当前复现范围

- 官方项目：[mental-world/Mentis](https://github.com/mental-world/Mentis)。固定提交 `7c6ea55e007a64233c3a0f987b6d229476f3fdf6`，位于 `external/mentis/`；不修改上游源码。
- `.venv/` 是项目独立环境。当前验证环境为 Windows、Python 3.13.11；已安装版本见 `requirements-lock.txt`。
- 复用原版状态解析、观察、行动分解、物理/心智转移、评分和决策流程；保留 direct 基线。
- MENTIS 复现入口仍是单步候选决策验证。新增的 `mwm_texture` 动作包可以连续执行静态照片上的观察、检查、忽略、采集和采用；模型自主调用这些工具的决策循环留在下一阶段。
- ProCrop 尚未安装。本轮先验证 MWM 和纹理任务的适配，使用相同的几何候选，减少额外变量。

## 本机直接检查

在仓库根目录执行，无需激活环境：

```powershell
.\.venv\Scripts\python.exe scripts\reproduce.py check
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts\reproduce.py plan --suite official --limit 1
```

`check` 和 `plan` 不会调用模型 API。预检报告写入 `outputs/offline/preflight.json`；缺少 API key 不影响离线预检通过。视频处理依赖 FFmpeg，本阶段没有使用视频。

离线测试用固定 JSON 响应替换模型传输，保留真实的编排、JSON 解析、Schema 和图像编码，并禁止创建网络客户端。覆盖官方两条示例、direct、部分/全部分支失败、图像传输、画像传递和标签隔离。固定响应中的选择由测试夹具指定，不作为模型能力或准确率证据。

## 首次真实 API 调用

根目录的 `.env` 保存本机配置；新环境可从 `.env.example` 复制并填写：

```dotenv
OPENAI_API_KEY=本机填写真实密钥
MWM_MODEL=账户中实际可用的模型名称
# 使用兼容服务时，设置其可信地址：
# OPENAI_BASE_URL=https://your-provider.example/v1
```

纹理实验要求模型同时支持图像输入、Chat Completions 和 `response_format=json_object`。官方配置中的默认模型名称不代表当前账户已经有访问权限。密钥保存在本机 `.env`，不要放入聊天、提交或报告。

以下 `run` 命令会进行真实 API 请求。先只运行官方一条示例：

```powershell
.\.venv\Scripts\python.exe scripts\reproduce.py run --suite official --system both --limit 1
```

本次已核实账户可用的 Luna 模型 ID 是 `gpt-6-luna`；可填写 `MWM_MODEL=gpt-6-luna`，或在命令后加 `--model gpt-6-luna`，无需改动 `.env`。

它分别运行 direct 和未修改的 MENTIS。四个候选时，正常流程名义调用量是 1 + 12 = 13 次；官方 `demo_1` 答案为 A。检查完整状态、分支和输出，而不只看最终字母。产物写入 `outputs/api/official_<run_id>/`。

`configs/smoke.yaml` 设为低并发、应用层不重试。上游的行动分解回退和 SDK 内部重试仍可能增加请求数，因此上述数字不是请求上限。上游失败调用也可能未完全计入 stats；实际费用以服务商记录为准。若首条样本请求失败或结构检查异常，本地入口立即停止后续样本。

## 最小纹理概念检查

从原素材压缩包中准备两张广图：`IMG_0032.JPG` 与 `IMG_3238.JPG`。原图保留在压缩包，实验图经 EXIF 转正并缩小到最长边 1280；来源、尺寸和 SHA256 记录在 `data/texture_smoke/manifest.json`。

```powershell
.\.venv\Scripts\python.exe scripts\prepare_texture_smoke.py
```

打开 `data/texture_smoke/index.html` 可本地查看。共 8 条输入：2 个场景 × 2 份合成画像（自然不规则 / 几何重复）× 2 种候选顺序。四象限候选要求“下一步放大检查哪里”，没有预设胜者、真实艺术家标签或提前提供的局部观察。预览红框不会发送给模型。

先检查同一场景两种画像的请求计划，再实际调用：

```powershell
.\.venv\Scripts\python.exe scripts\reproduce.py plan --suite texture --sample-id IMG_0032__organic__canonical --sample-id IMG_0032__geometric__canonical --limit 2
.\.venv\Scripts\python.exe scripts\reproduce.py run --suite texture --sample-id IMG_0032__organic__canonical --sample-id IMG_0032__geometric__canonical --limit 2
```

两条输入各比较 direct 和 MWM，正常流程名义合计 26 次调用。完整 8 条可用 `--limit 8`，名义合计 104 次。依据稳定 `region_id` 比较选区，不能直接比较选项字母；候选顺序控制会重新分配字母。

### 画像适配的原因

上游图像状态解析不读取 `story.text` 或 `target_agent`，并将 `scene_context` 解释为人物身份提示；direct 也不读取 `target_agent`。直接增加自定义画像字段会导致偏好丢失或比较信息不公平。

`scripts/mentis_support.py` 中的 `ArtistMentisEngine` 仅替换纹理实验的初始状态提示：把 `scene_context` 中公开、已知的艺术家任务与偏好显式纳入状态，同时保留图像作为物理证据。direct 收到相同图像、公开说明、问题和候选；评分权重及后续 MENTIS 流程保持原样。该结果应称为“艺术家说明适配实验”，与原版官方示例复现分开。

### 如何判断概念有用

1. **工程可用：** 真实 API 返回完整、非空状态与分支，候选选择有效，失败可定位。
2. **条件化有效：** 在同一图像与候选上，已知偏好进入初始心智状态；选择有可见证据支撑，并能合理响应不同偏好。改变选项顺序后应主要保持物理选区的一致性。两种偏好不一定必须选择不同区域，需要结合图像判断。
3. **艺术家认可：** 在独立的新场景中，以同一艺术家的实际接受/拒绝和操作记录检查结果，再与相同输入的 direct 比较。先准备约 10–20 个场景、少量真实过程记录作逐例核对，后续按失败情况增加数据。

只有第 3 项能提供真实艺术家行为模拟的证据。模型自己生成的解释、合成偏好控制和离线夹具均不能替代艺术家标注。首轮也无法仅凭几个案例证明 MWM 优于 direct。

## 可执行动作与 LLM 工具

`mwm_texture` 是独立的 Python 包，动作由 Pillow 和确定性坐标映射执行。模型负责选择动作，环境负责提供真实像素。工具定义可以通过 API 客户端的 `tools` 参数注册，宿主程序将模型返回的工具调用交给 `TextureToolbox.invoke()` 执行。

| 工具 | 操作 |
| --- | --- |
| `texture_observe` | 返回当前观察图和状态，不消耗动作预算 |
| `texture_inspect` | 根据已返回的观察 ID 与相对选区，从原图读取局部 |
| `texture_ignore` | 记录某个已观察区域的忽略原因与证据，不读取新的局部图 |
| `texture_capture` | 把已观察视窗保存为原图分辨率的待定候选 |
| `texture_decide` | 对已采集候选单独执行接受或拒绝 |
| `texture_stop` | 以已选择、没有合适纹理、预算用完三种结果结束 |

观察 ID 由环境产生。输入 `bbox_xywh_norm=[x,y,w,h]` 相对于指定的观察视窗；`[0,0,1,1]` 表示该视窗全部内容。返回的观察框统一使用 EXIF 转正原图坐标，并标明 `coordinate_reference`。引用此前的概览 ID 可以返回更广的视野。

每次检查都从原图裁剪，输出不会放大插值。每张已观察图带有稳定区域 ID、原图像素框、显示尺寸、源图哈希和观察图哈希。采集保存全分辨率文件，视觉判断的证据仍是已经返回的观察。动作记录保存在 `history.jsonl` 与 `session.json`，可用于审计；当前 session 在内存中运行。

非法参数和未知观察 ID 会在改变状态前拒绝。若动作已执行而日志持久化失败，工具会明确返回 `state_changed=true` 与当前状态，并将会话设为 `faulted`，供宿主检查和重新建会话；不会把已执行动作伪报成未执行。图片回传前也会核对已记录的观察图哈希。

可执行本地固定动作回放：

```powershell
.\.venv\Scripts\python.exe scripts\demo_texture_tools.py
```

脚本从现有素材包读取 `IMG_0032.JPG`，执行“观察 → 检查 → 忽略 → 检查另一处 → 采集 → 接受 → 停止”，在 `outputs/texture_tools/` 生成 HTML 回放、工具定义、状态与原图裁剪。也可以用 `--image path/to/photo.jpg` 指定图片。**动作由脚本预先指定，运行不调用模型 API，不代表模型已经自主完成采风。**

宿主程序可以这样连接动作包：

```python
from mwm_texture import TextureSession, TextureToolbox

with TextureSession("photo.jpg", "outputs/my_session") as session:
    toolbox = TextureToolbox(session)
    tool_definitions = toolbox.responses_tools()
    overview = toolbox.invoke("texture_observe", {})
    # 将 tool_definitions 提供给模型；在宿主收到模型的 function_call 后：
    # result = toolbox.invoke(call.name, call.arguments)
    # function_output = result.as_responses_output(call.call_id)
```

Responses 的工具结果同时包含 JSON 元数据与 `input_image` 内容块；宿主将其与模型原始 output（含 function_call 及必要的推理项）一起回传。工具结果中的图片来自已经执行的观察，图片 Base64 不会作为普通 JSON 文本发送。Chat Completions 也提供对应定义和回传适配。

接入 `gpt-6-luna` 时建议使用 Responses：该模型在 Chat Completions 的原生 function calling 要求 `reasoning_effort=none`；Responses 可以保留推理能力。这个动作包本身不依赖 OpenAI SDK，也不加载密钥。

`max_actions` 限制检查、忽略、采集和采用操作；停止在预算耗尽后仍可调用。真正接入模型循环时，还要单独限制模型轮次和 tokens，因为读取当前观察不消耗动作预算。第一版固定照片环境模拟数字取景，实际走动与改变曝光后的重拍需要另外的观测和执行接口。

包元数据位于 `pyproject.toml`；可用 `python -m pip install .` 安装，核心依赖仅为 Pillow。原版 MENTIS 实验继续使用原入口和依赖。

## 重建环境

当前环境已建好。在另一台 Windows 机器上、Python 和 Git 可用时执行：

```powershell
powershell -ExecutionPolicy Bypass -File scripts\bootstrap.ps1
```

脚本仅对当前进程设置执行策略；使用项目内虚拟环境和锁定依赖，不会调用模型 API。若现有上游 checkout 不符合固定提交，会停止供人工检查。其他操作系统需按对应虚拟环境路径安装并验证。

## 文件位置

- `reproduction/upstream.json`：上游地址与固定提交。
- `scripts/reproduce.py`：离线预检、请求计划、限量真实调用和结构检查。
- `scripts/mentis_support.py`：输入校验、输出检查与画像适配。
- `scripts/prepare_texture_smoke.py`：确定性生成实验输入与本地预览。
- `tests/test_offline.py`：禁止联网的原版管线协议测试。
- `mwm_texture/`：图像动作环境、JSON Schema 工具及 Responses/Chat 图像结果适配。
- `scripts/demo_texture_tools.py`：不调用模型的动作工具回放。
- `tests/test_texture_tools.py`：原图像素、坐标、证据边界、动作预算和工具适配测试。
- `.env.example`：本地配置模板；`.env`、虚拟环境、生成素材和运行产物均已加入忽略规则。
- `reproduction/runs/`：纳入版本管理的小规模复现证据，包含配置、原始预测与汇总。
- 原始素材压缩包保留在本地，不纳入 Git。重新运行纹理输入准备时，需要将它放回仓库根目录；来源、成员和 SHA256 见 `reproduction/texture_sources.json`。
