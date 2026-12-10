# 唐嘉豪｜事故检测、视频扩充和单／多视角评测

个人分支从 CrashLens MVP 提交 3935c3c 建立。使用同一个 Simple-TAD DoTA VideoMAE-S 检查点，对照单路固定监控、三路最高分和三路时间一致性融合。40 段均为 DeepAccident CARLA 仿真素材。

## 验收结果

| 样本 | 方法 | 判对 | 召回 | 误报 | 可见事件定位 ±0.5 s | 片尾代理定位 ±0.5 s |
|---|---|---:|---:|---:|---:|---:|
| MVP 20 段 | 固定监控 | 13/20 | 3/8 | 2 | — | 2/8 |
| MVP 20 段 | 三路最高分 | 14/20 | 4/8 | 2 | — | 4/8 |
| MVP 20 段 | 时间一致性 | 14/20 | 4/8 | 2 | — | 4/8 |
| 新增 20 段 | 固定监控 | 14/20 | 6/10 | 2 | 1/2 | 3/7 |
| 新增 20 段 | 三路最高分 | 14/20 | 6/10 | 2 | 1/2 | 2/7 |
| 新增 20 段 | 时间一致性 | 15/20 | 7/10 | 2 | 1/2 | 5/7 |
| 全部 40 段 | 固定监控 | 27/40 | 9/18 | 4 | 1/2 | 5/15 |
| 全部 40 段 | 三路最高分 | 28/40 | 10/18 | 4 | 1/2 | 6/15 |
| 全部 40 段 | 时间一致性 | 29/40 | 11/18 | 4 | 1/2 | 9/15 |

新方案在新增 20 段上比三路最高分多答对 1 段，全量比单监控多答对 2 段。全量有 6 段纠正和 4 段退化，误报总数相同，但发生在不同片段。人工可见事件只有 2 段，定位命中没有提高。片尾代理分开报告，漏报计为定位未命中。case115 只计官方分支分类，未核实可见接触时点。

[评测清单](../benchmarks/tangjiahao_manifest.json) · [独立参考标签](../benchmarks/tangjiahao_references.json) · [全量 CSV](../outputs/tangjiahao-benchmark/benchmark.csv) · [逐例 JSON](../outputs/tangjiahao-benchmark/benchmark.json) · [case07 复现](../outputs/tangjiahao-rerun-v1/verification.json)

## 样本与标定

现有 Mini 的 20 段沿用 MVP 中性编号、输入区间和官方碰撞元数据。官方测试第 1 分包的 ZIP 目录中有 52 个三路视角分支条目，16 组同时具有事故与正常版本。按场景名字排序等距选择 10 组，新增 case101–case120，选择在模型推理之前完成。20 段全部取齐，6 组符合条件但未抽中。新增分类标签取官方 test.txt 中的事故／正常分支。case101 和 case109 有独立人工可见时间，其余用于定位的片段以片尾为代理。清单保留正常通行和近距离横穿、接近后未发生明显碰撞的对照。官方分类标签反映发布者划分，个别画面不足以核实接触。 [DeepAccident 官方下载](https://deepaccident.github.io/download.html)

三种方法使用同一输入区间和相同的路侧分数。每窗 16 帧、步长 8 帧，补算片尾窗口，10 FPS。每个方法分别以 MVP 负例分数的第 90 百分位作为阈值，评估 MVP 时去掉同场景全部样本。新增分包使用冻结的 MVP 标定集，固定、三路最高分、时间一致性阈值分别约为 0.8120、0.9204、0.8273。JSON 逐例保存精确阈值和所用负例 ID。

时间一致性融合在其他机位寻找终点相差不超过 0.4 秒且与候选窗口重叠的窗口。设候选原分为 s，其他视角的同期最高分为 c，融合风险为 s × (0.85 + 0.15c)。case06 的最高峰仍来自路侧第 48 帧，0.8328，经融合为 0.7439，低于多视角阈值 0.8293，仍漏报。case33 的车载 A 第 24 帧原分 0.9606，同期支持仅 0.0888，融合降到 0.8293，仍高于阈值 0.8088。一个补充视角可用时可以比较两路，缺所有补充视角时保留固定结果。没有共同窗口时，多视角状态为 unavailable。

## 答辩回放

这 6 段按展示效果和错误类型选取。报告准确率以全量 40 段和分组明细为准。

| 案例 | 结果与回放观察点 |
|---|---|
| case07 | 路侧漏报，三路融合检出。车载 A 原始帧 57–72（5.6–7.1 s），车载 B 同期也有高分。 |
| case102 | 正常通行负例。车载 B 第 56 帧孤立峰使三路最高分误报，时间一致性融合压低至 0.7936。 |
| case106 | 固定监控第 32 帧误报，三路融合排除。可对照同场景事故变体 case105。 |
| case107 | 两组均报警，固定峰值在第 24 帧，三路最高分在车载 B 第 40 帧，时间一致性选车载 A 第 46 帧。按片尾代理比较。 |
| case113 | 雨中事故变体。固定与三路最高分均漏报，时间一致性在车载 B 第 54 帧恢复报警。 |
| case118 | 正常分支，两路在第 64 帧附近同时给高分，时间一致性引入误报。 |

## 运行命令

在分支根目录执行。Python 环境可按项目 [README](../README.md) 安装。本次实测使用 Windows、Python 3.12.16、CPU PyTorch 2.8.0、OpenVINO 2026.5.0、OpenCV 4.12.0.88。

```powershell
# 用已提交的分数复算发布基线及当前 40 段评测
python evaluate_accidents.py --scoring pretrained3 --negative-quantile 0.90
python evaluate_accidents.py --manifest benchmarks/tangjiahao_manifest.json --output outputs/tangjiahao-benchmark

# 获取 case07，输出到新目录以重新执行原始图像推理
python dataset.py --manifest benchmarks/tangjiahao_manifest.json --select case07
python accident_events.py case07 --output outputs/tangjiahao-rerun-local
python accident_pretrained.py --views three --stride 8 --output outputs/tangjiahao-rerun-local case07

# 重跑新增 20 段
$newCases = 101..120 | ForEach-Object { "case$_" }
$subset = foreach ($id in $newCases) { '--select'; $id }
python dataset.py --manifest benchmarks/tangjiahao_manifest.json @subset
python accident_pretrained.py --manifest benchmarks/tangjiahao_manifest.json --output outputs/tangjiahao-fresh @newCases

# 生成答辩回放
$demoCases = 'case07', 'case102', 'case106', 'case107', 'case113', 'case118'
$subset = foreach ($id in $demoCases) { '--select'; $id }
python dataset.py --manifest benchmarks/tangjiahao_manifest.json @subset
python accident_review_clips.py --manifest benchmarks/tangjiahao_manifest.json --benchmark outputs/tangjiahao-benchmark/benchmark.json --output outputs/tangjiahao-replays @demoCases

python -m unittest discover -s tests -v
```

采用本地官方 ZIP 时，给 dataset.py 加 --archive，并用 --select 选择来自这个 ZIP 的案例。程序验证分支路径、各视角的连续帧号和 JPEG 的 CRC。使用 outputs/tangjiahao-fresh 的新分数评测时，把清单中对应案例的 score_file 指向相应输出路径。原始帧和 MP4 由命令在本地产生。

## 看板接入和已知问题

评测与看板可以使用同一个纯函数 `accident_fusion.fuse_risks(series, "roadside", thresholds)`。它输出两模式的报警状态、分数、阈值、候选相机、起止时间和原始起止帧。已有 pretrained.json 可用 from_pretrained(data, fps) 转换。新增的 detection.json 由评测脚本逐案例输出。case07 的全新推理和离线评测报警一致，主相机均为车载 A，窗口均为原始第 57–72 帧。看板分支可直接读该文件，界面端联调由团队合并时验收。

需要按实际录像条件重新标定阈值。两处人工可见参考只适合做案例核验。测试组 20 段为按分包抽样，结果受场景构成和分数阈值影响。三路分数强相关时仍会共同误报，case118 是实例。case06 和 case33 的既有错误在新规则下仍出现。
