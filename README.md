# CrashLens

**Multi-View Traffic Accident Detection and Evidence Review**

CrashLens 将固定路侧录像与车载录像放在同一时间轴上，用 Simple-TAD 提取事故候选片段。看板可以对比单视角和多视角结果、查看异常分数、跳到证据帧、生成同步回放并导出 JSON。

## 团队协作

各实现分支以 MVP 提交 `3935c3c` 为共同起点，独立开发和验收。四条分支现已合并，统一入口、测试结果和已知限制见[集成验收](docs/集成验收.md)。开工与提交步骤、输出字段和验收约定见 [团队接口与分支规范](docs/team/00-团队接口与分支规范.md)。

| 组员 | Git 分支 | 任务与验收 |
|---|---|---|
| 邹昊田 | `feat/zouhaotian-sync-reid` | [自动时间对齐与跨视角车辆匹配](docs/team/01-邹昊田-时间对齐与车辆匹配.md) |
| 唐嘉豪 | `feat/tangjiahao-detection-benchmark` | [事故检测、视频扩充和单／多视角评测](docs/team/02-唐嘉豪-事故检测与视频评测.md) |
| 覃竟峰 | `feat/qinjingfeng-evidence-report` | [双方初步责任分析与 Qwen／DeepSeek 对比](docs/team/03-覃竟峰-双方初步责任分析与模型对比.md) |
| 曲懿涵 | `feat/quyihan-dashboard-review` | [看板 UI 与人工复核效率实验](docs/team/04-曲懿涵-看板与复核效率实验.md) |

各分支交付时附运行命令、实际案例输出、验收记录和已知问题。个人文档中的新增功能和命令是实施目标，当前集成版的启动与复现方式见下文。

## 安装环境

已在 Windows、Python 3.13.5、PyTorch 2.8.0 和 OpenVINO CPU 上验证。GPU 和在线 API 都不是启动看板的必要条件。

```powershell
git clone https://github.com/genshin-pines/CrashLens.git
cd CrashLens
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install torch==2.8.0 torchvision==0.23.0 --index-url https://download.pytorch.org/whl/cpu
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 仓库随附模型

普通克隆会取得 Simple-TAD、YOLOv8n 与车辆 ReID 的权重，以及 Simple-TAD 推理代码。首次分析会将 Simple-TAD 检查点转换成 OpenVINO 模型并缓存在 `weights/`。权重来源、许可和校验值见 [第三方说明](THIRD_PARTY.md)。

## 启动看板

```powershell
.\.venv\Scripts\python.exe -m streamlit run dashboard.py --server.address 127.0.0.1
```

打开 [http://127.0.0.1:8501](http://127.0.0.1:8501)，选「导入录像」，先上传作为基线的一路，再上传同一事件的其他视角。同步录制可保留零偏移。某路晚 1.2 秒开始录制时，该路填写 `+1.2`。程序只分析各路共同覆盖的时间，长录像可以指定分析起止时间。新录像如存在时钟漂移或可变帧率，需先校准时间轴。

点「载入录像」后展开「复核 / 重新计算本地录像」。若起点未知，勾选「自动估计时间偏移」，点「对齐并匹配车辆」后再点「计算」。未对齐的镜头会排除。要人工校正，在导入面板填写各路偏移后重新载入，取消自动估计再匹配。直接点「计算」会采用载入时填写的偏移。普通上传支持检测与车辆匹配，灯组及停止线分析还需要配置路口几何信息。

### 手动配置 API（可选）

看板的事故检测、同步回放和导出在本地运行。执行额外的视觉复核或模型生成报告时，按需在仓库根目录创建本地配置。

```powershell
if (-not (Test-Path .env)) { Copy-Item .env.example .env }
```

打开 `.env`，**手动填写你自己的密钥**。请把实际密钥留在 `.env` 中，并保持提交的 `.env.example` 为空模板。Git 已忽略 `.env` 和其他 `.env.*` 私有配置。

| 变量 | 用途 |
|---|---|
| `DEEPSEEK_API_KEY` | DeepSeek 结构化报告，默认模型为 `deepseek-flash` |
| `DASHSCOPE_API_KEY` | 使用云端 Qwen 做视觉复核时填写 |
| `VLM_BASE_URL`、`VLM_MODEL` | 模板默认连接本机 `127.0.0.1:8189/v1` 的 `qwen3-vl-local`。使用 DashScope 时，手动填写同地区的兼容接口和模型名 |

只用 DeepSeek 根据结构化事实生成文字报告时，配置 `DEEPSEEK_API_KEY`，运行 `.\.venv\Scripts\python.exe run.py --case case01 --mode multi --text-only`。Qwen 用于可选的图像复核，本地版可以按下文启动。DeepSeek 直接看图与本地 Qwen 路线的实测结果见[模型对照记录](docs/report_routes_validation.md)。

只做本地跟踪、匹配与规则核查时，运行 `.\.venv\Scripts\python.exe run.py --case case01 --mode multi --no-vlm`。

### 启用本地 Qwen 视觉复核（可选）

Qwen 权重和视觉投影约 1.55 GB。用下面的脚本从官方模型库下载并校验文件，再启动 Windows x64 CPU 版服务。`.env.example` 中的默认地址与模型别名可直接使用。

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\download-qwen.ps1
$zip = Join-Path $env:TEMP 'llama-b12858-bin-win-cpu-x64.zip'
curl.exe --fail --location --retry 3 'https://github.com/ggml-org/llama.cpp/releases/download/b12858/llama-b12858-bin-win-cpu-x64.zip' --output $zip
if ($LASTEXITCODE -ne 0) { throw 'llama.cpp 下载失败' }
Expand-Archive -Path $zip -DestinationPath weights/llama -Force
.\weights\llama\llama-server.exe --model weights/qwen-modelscope.gguf --mmproj weights/mmproj-modelscope.gguf --alias qwen3-vl-local --host 127.0.0.1 --port 8189 --ctx-size 4096
```

## 复现仿真案例

当前评测覆盖 80 段、每段三路，原始媒体保存在本地 data/input。以下命令在上文安装的虚拟环境中运行。前两段足以演示报警与证据定位，全量下载用于检查 80 段。

```powershell
.\.venv\Scripts\python.exe dataset.py --manifest benchmarks/tangjiahao_expanded_manifest.json --select case07 --select case05
.\.venv\Scripts\python.exe run.py --team-manifest samples/sync/case05_synchronized.json --no-vlm
.\.venv\Scripts\python.exe dataset.py --manifest benchmarks/tangjiahao_expanded_manifest.json
.\.venv\Scripts\python.exe verify_detection_delivery.py
```

统一入口默认写入 `outputs/team/case05/multi`，刷新看板查看。用 `--output data/runs/case05` 可隔离复跑。原始检测评测和重跑结果的区别见[集成验收](docs/集成验收.md)。

### 早期 MVP 复现

仓库共享 [20 段逐案例对照 CSV](benchmarks/comparison_pretrained3_q90.csv)、[结构化实验输出](outputs/)、[完整验证记录](validation.md)和 [项目文档](docs/)。DeepAccident 原始帧从官方 Mini 获取，[案例清单](benchmarks/deepaccident_cases.json)列出了 20 段片段的原目录和分支。刚克隆时看板进入导入模式，完成以下下载后可直接选择 case07，查看由单监控漏报变为多视角检出的对照，并在看板导出同步回放。

```powershell
.\.venv\Scripts\python.exe dataset.py --scenario Town10HD_type001_subtype0001_scenario00014 --case case07 --view infrastructure/Camera_Front --view ego_vehicle_behind/Camera_Front --view other_vehicle_behind/Camera_Front
```

已有官方 Mini ZIP 时，可向 `dataset.py` 添加 `--archive <ZIP路径>`。若远端不支持按需读取或达到下载限额，请从 [DeepAccident](https://deepaccident.github.io/download.html) 获取 Mini ZIP，再用本地路径提取。取齐所需案例后，可运行 `accident_events.py` 和 `accident_pretrained.py` 重新计算，再用 `evaluate_accidents.py` 评分。查看 [案例说明](case_notes.md)中的早期辅助试验所需视频和设置。

现有准确率来自 [DeepAccident CARLA 仿真](https://deepaccident.github.io/)。真实数据可参考 [TUMTraf-Accid3nD 路侧录像](https://accident-dataset.github.io/) 和 [DoTA 行车记录仪录像](https://github.com/MoonBlvd/Detection-of-Traffic-Anomaly)。真实多视角对照需要采集同一事件的可对齐录像，并重新测量准确率。
