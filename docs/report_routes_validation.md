# 03｜事故双方初步判断与模型对照验收

## 复现

个人分支为 `feat/qinjingfeng-evidence-report`，基线提交为 `3935c3c`。实测使用 Windows、Python 3.13.12、PyTorch 2.12.0 CPU、OpenCV 5.0.0、NumPy 2.4.4、OpenVINO 2026.5.0、llama.cpp b12858 CPU 和 Qwen3-VL-2B Instruct Q4_K_M。DeepSeek API 返回的模型名为 `deepseek-flash`。

在仓库根目录执行以下命令。模型安装、权重校验和配置见 [README](../README.md)。复现在线实验时配置本机的 `DEEPSEEK_API_KEY`，并让 `VLM_BASE_URL` 指向本地 Qwen 服务。

```powershell
python dataset.py --case case01 --scenario Town01_type001_subtype0001_scenario00003 --view infrastructure/Camera_Front --view ego_vehicle_behind/Camera_Front --view other_vehicle_behind/Camera_Front
python dataset.py --case case05 --scenario Town03_type001_subtype0001_scenario00024 --view infrastructure/Camera_Front --view ego_vehicle_behind/Camera_Front --view other_vehicle_behind/Camera_Front
python compare_report_routes.py --manifest benchmarks/report_routes.json --route both --output outputs/team
python compare_report_routes.py --manifest benchmarks/report_routes.json --route offline --output outputs/team
python -m unittest discover -s tests -v
```

线上对照产生 `facts.json`、`report.json`、`result.json` 和报告模型响应。逐项评分记录模型原始值、通过校验后的值、拒绝原因及参考帧命中数。离线复用 MVP 的事实和报告，可用原始帧重建缺失的截图。各模式的同一份 JPEG 输入由两路线共用，输入 SHA-256 可核对。人工参考单独用于评分。 [逐项评分](../outputs/team/scores_both.csv) · [运行记录](../outputs/team/routes_both.json) · [人工参考](../data/ground_truth/report_routes.json)

## 原始画面复核

| 案例 | 可回查证据 | 初步判断的证据缺口 |
| --- | --- | --- |
| case05 | 路侧第 37–38 帧记录紫色 SUV 穿过配置的入口边界。同步的车载 B 拍到适用绿灯与同车。路侧与车载第 51–54 帧可复核两车接近。 | 边界为近似线，接触与完整因果链仍待确认。MVP 复跑中，固定视角灯色未知，多视角取到绿灯。 |
| case01 | 路侧第 23–24 帧记录入口行为及绿灯。车载 B 第 33–34 帧出现另一组红灯。 | 红灯与被观察车辆、进口方向及入路口时刻的对应关系缺证据，接触待定。 |
| case07 | 比对路侧和车载 A 第 52、62、68、72、74 帧。车载 A 拍到红车贴近并遮住画面。 | 画面遮挡接触点，无法在两路中同时确认双方身份、各自适用灯组和是否越过实际停止线。 |
| case10 | 比对路侧和车载 A 第 66、75、81、88、93 帧。夜间车载可见红色消防车驶过近景。 | 夜间路侧无法连续确认双方与车载画面的对应，停止线和接触过程缺失。 |

四个筛查案例中未取得同时覆盖实际停止线、适用信号、双方身份和接触因果的完整正例。正向逻辑分支以构造数据验收，真实素材的双方判断保留待定。 [MVP 验证记录](../validation.md)

## 接口与回归

- 新版事实和报告使用 `schema_version: 1`。证据加入 `source_frame_id`，优先读取相机源帧号，旧数据可从数字文件名回填。新增 `route` 和两条 `party_assessments`。旧版报告及事实字段仍可读取。
- 双方初步判断由规则程序核查。相同车辆、灯组、时间和适用条件齐备时可以形成违规候选。责任倾向还要求同一对车辆的可见接触，以及将具体行为连接到接触的时序证据。模型提出的 A／B 结论须与程序核查结果一致。
- `case05` 的旧入口在隔离目录完成 56 帧固定视角离线运行和 56 帧三视角 DeepSeek 文本运行。`check.py --case case05` 核对了两个模式的证据路径、时间戳和报告引用。回归测试覆盖错灯组、入口代理、错时间、错车辆、因果帧顺序、缺密钥、API 失败、坏图和伪造结论。

## 双路线正式实测

2026 年 12 月 10 日实测两个案例、两种视角模式和两条路线，共 8 份通过结构和证据校验的报告。每条路线有 24 项事实及 8 条双方判断。下表按「正确／错误／待定」计数，参考判为未知且模型输出未知的行计入待定。

| 项目 | 本地 Qwen → DeepSeek 文本 | DeepSeek 直接看图 |
| --- | ---: | ---: |
| 入口边界 | 3／0／1 | 0／0／4 |
| 适用灯色 | 2／0／2 | 2／0／2 |
| 跨视角车辆身份 | 0／0／4 | 0／0／4 |
| 碰撞接触 | 0／0／4 | 0／0／4 |
| 方向／遮挡 | 0／0／8 | 0／0／8 |
| 参考证据帧命中 | 10／10 | 4／4 |
| A／B 分别与参考一致 | 4／4、4／4 | 4／4、4／4 |
| 推理到报告中位数 | 21.904 秒 | 5.130 秒 |
| DeepSeek 输入／输出 token | 8,148／778 | 13,252／1,116 |
| API 费用估算 | 约 $0.000748 | 约 $0.000945 |

两条路线所有 A、B 均为待定。Qwen 原始输出中有 12 项在参考为未知时仍给出判断，直接视觉路线有 1 项。Qwen 有 1 次入口引用校验失败，2 次灯组引用校验失败，其中一次在 `case05 fixed` 将其他画面误作适用红灯。4 次接触判断因缺少可绑定到双方的连续证据而被拒绝。DeepSeek 的失败项为单视角跨镜头身份判断。两条视觉路线在此次 `case05 multi` 对照中均未输出适用绿灯，也未确认同车，原有轨迹与 HSV 组合的复跑成功给出了这两项证据。

| 用例 | Qwen 路线正确／错误／待定 | DeepSeek 路线正确／错误／待定 |
| --- | ---: | ---: |
| case01 fixed | 2／0／4 | 1／0／5 |
| case01 multi | 2／0／4 | 1／0／5 |
| case05 fixed | 1／0／5 | 0／0／6 |
| case05 multi | 0／0／6 | 0／0／6 |

本地 Qwen 服务冷启动约 3.063 秒。墙钟时间和缓存命中情况按请求保存。估算使用 DeepSeek 官方非高峰美元价格与实际 token，包含本轮对照中的 DeepSeek 请求，不含本地硬件成本、前期试跑及单帧探测。单帧探测用 `case05` 路侧第 37 帧，返回 HTTP 200 和 `purple car`。 [运行环境](../outputs/team/report_runtime.json) · [单帧探测](../outputs/team/report_vision_probe.json) · [官方定价](https://api-docs.deepseek.com/quick_start/pricing/)

**默认路线建议**使用本地结构化证据与 Qwen 视觉复核，再由 DeepSeek 文本整理。该路线可以保留可核对的轨迹、灯组和帧引用，且本次对照提取了更多可确认事实。需要快速复核时可选 DeepSeek 直接看图。小样本中该路线更快、输出也更保守。继续使用同一规则及证据校验门槛。首轮 `case05` 的 Qwen 响应曾出现枚举错误和 JSON 截断，增加本地输出结构约束后正式复跑全部完成。 [试跑记录](../outputs/team/report_routes_pilot.json)
