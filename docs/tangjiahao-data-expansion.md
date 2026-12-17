# CrashLens 数据扩充与独立测试

## 数据与筛选

在已有 40 段上新增 40 段，合计 80 段。新增两个官方分包各提供 10 个场景，每个场景选事故和正常两个变体，使用同步的固定监控和两路车载前视 RGB。实际提取并推理 9,543 张原始图像，120 路片段。片段以官方分支标记事故／正常，每路帧号连续，三路至少共同覆盖 32 帧。排除已用场景，按场景 ID 排序等距抽样，筛选先于推理。验证分包符合条件的场景有 13 个，测试分包有 16 个。 [DeepAccident 官方数据](https://deepaccident.github.io/download.html)

[扩充清单](../benchmarks/tangjiahao_expanded_manifest.json) · [标签及画面复核](../benchmarks/tangjiahao_expanded_references.json)

两轮复核后共 14 段具有可见接触时间，其中独立测试组 7 段。详见[最终验收](tangjiahao-acceptance.md)。接触时间未核实的新增视频仍参与分类评分。case307 是固定监控看不到接触位置的正例，车载 A 第 35 帧看到横穿车辆碰到前车。case308 是同场景的正常变体，消防车横穿时 SUV 停等。case309 和 case310 分别展示救护车发生接触和仅横穿视野，适合用来区分碰撞与视觉遮挡。

## 验证方法

原版融合用 MVP 校准参数跑全量 80 段。另用 val_01 的 20 段同时重新选择单路和多路报警阈值。多路比较同步支持折扣 0、0.15、0.30、0.50，按验证组平衡准确率和特异率选参数。参数只根据验证组确定，之后在场景完全独立的 test_02 上比较原阈值与新阈值。Simple-TAD 检查点与推理窗口沿用现有实现。

[80 段全量结果](../outputs/tangjiahao-expanded-benchmark/benchmark.csv) · [验证和测试组逐条对照](../outputs/tangjiahao-calibration/calibration.csv) · [阈值及全部汇总](../outputs/tangjiahao-calibration/calibration.json)

## 实测结果

| 范围与方案 | 判对 | 事故召回 | 误报 | 可见接触定位命中 ±0.5 秒 |
|---|---:|---:|---:|---:|
| 全部 80 段，原单路配置 | 53/80 | 20/38 | 9 | 7/14 |
| 全部 80 段，原多视角配置 | 58/80 | 24/38 | 8 | 9/14 |
| 独立测试 20 段，原单路配置 | 15/20 | 7/10 | 2 | 4/7 |
| 独立测试 20 段，原多视角配置 | 14/20 | 7/10 | 3 | 4/7 |
| 独立测试 20 段，重新标定的单路 | 12/20 | 8/10 | 6 | 4/7 |
| 独立测试 20 段，重新标定的多视角 | 14/20 | 7/10 | 3 | 4/7 |
| 独立测试 20 段，学习式多视角分类 | 12/20 | 8/10 | 6 | 4/7 |

验证组重新选出的多视角阈值 0.8273 和折扣 0.15 与原配置一致。固定监控阈值降至 0.5903 后，在独立测试多抓 1 段事故并新增 4 段误报。另外用原 40 段和验证组 20 段训练带正则化的逻辑回归，输入路侧峰值、融合候选原始峰值、融合峰值和同一时刻的第二路最高分。独立测试用固定分类阈值 0.5，回放候选窗口仍来自时间一致性融合。分类多抓 1 段事故并新增 3 段误报。本轮保留已发布的报警配置。

case307 在独立测试中由单路漏报变为多视角检出，正常对照 case308 两者均未报警。case306 是近距离车辆进入多路画面触发误报的对照。case319 的夜间雨天画面很暗，两者均漏报，官方分支之外的接触帧未能确认。真实路测表现仍需单独验证。

## 运行

安装依赖和模型权重的方式见 [项目 README](../README.md)。下列命令基于已保存的 Simple-TAD 分数复算。

```powershell
python evaluate_accidents.py --manifest benchmarks/tangjiahao_expanded_manifest.json --output outputs/tangjiahao-expanded-benchmark
python calibrate_accidents.py --manifest benchmarks/tangjiahao_expanded_manifest.json --output outputs/tangjiahao-calibration
python -m unittest discover -s tests -v
```

重新取回新增原始帧时执行下列命令。选多个案例时重复传入 --select。

```powershell
$ids = @(201..220) + @(301..320) | ForEach-Object { "case$_" }
$selection = foreach ($id in $ids) { '--select'; $id }
python dataset.py --manifest benchmarks/tangjiahao_expanded_manifest.json @selection
python accident_pretrained.py --manifest benchmarks/tangjiahao_expanded_manifest.json --output outputs/round2-rerun @ids
```

给原始帧下载加 --archive 即可使用官方本地 ZIP，每次选来自同一个 ZIP 的案例。若要用重新生成的分数评测，把案例 score_file 指向新路径。
