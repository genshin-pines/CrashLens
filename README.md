# CrashLens

**Multi-View Traffic Accident Detection and Evidence Review**

CrashLens 将固定路侧录像与车载录像放在同一时间轴上，用 Simple-TAD 提取事故候选片段。看板可以对比单视角和多视角结果、查看异常分数、跳到证据帧、生成同步回放并导出 JSON。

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

打开 [http://127.0.0.1:8501](http://127.0.0.1:8501)，选「导入本地视频」，先上传作为基线的一路，再上传同一事件的其他视角。同步录制可保留零偏移。某路晚 1.2 秒开始录制时，该路填写 `+1.2`。程序只分析各路共同覆盖的时间，长录像可以指定分析起止时间。新录像如存在时钟漂移或可变帧率，需先校准时间轴。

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

云端 Qwen 会接收供复核的图像，DeepSeek 报告接口接收结构化事实和证据索引。只做本地跟踪、匹配与规则核查时，运行 `.\.venv\Scripts\python.exe run.py --case case01 --mode multi --no-vlm`。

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

仓库共享 [20 段逐案例对照 CSV](benchmarks/comparison_pretrained3_q90.csv)、[结构化实验输出](outputs/)、[完整验证记录](validation.md)和 [3 份项目文档](docs/)。DeepAccident 原始帧从官方 Mini 获取，[案例清单](benchmarks/deepaccident_cases.json)列出了 20 段片段的原目录和分支。刚克隆时看板进入导入模式，完成以下下载后可直接选择 case07，查看由单监控漏报变为多视角检出的对照，并在看板导出同步回放。

```powershell
.\.venv\Scripts\python.exe dataset.py --scenario Town10HD_type001_subtype0001_scenario00014 --case case07 --view infrastructure/Camera_Front --view ego_vehicle_behind/Camera_Front --view other_vehicle_behind/Camera_Front
```

已有官方 Mini ZIP 时，可向 `dataset.py` 添加 `--archive <ZIP路径>`。若远端不支持按需读取或达到下载限额，请从 [DeepAccident](https://deepaccident.github.io/download.html) 获取 Mini ZIP，再用本地路径提取。取齐所需案例后，可运行 `accident_events.py` 和 `accident_pretrained.py` 重新计算，再用 `evaluate_accidents.py` 评分。查看 [案例说明](case_notes.md)中的早期辅助试验所需视频和设置。

现有准确率来自 [DeepAccident CARLA 仿真](https://deepaccident.github.io/)。真实数据可参考 [TUMTraf-Accid3nD 路侧录像](https://accident-dataset.github.io/) 和 [DoTA 行车记录仪录像](https://github.com/MoonBlvd/Detection-of-Traffic-Anomaly)。真实多视角对照需要采集同一事件的可对齐录像，并重新测量准确率。
