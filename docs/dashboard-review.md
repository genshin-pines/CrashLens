# CrashLens｜事故复核台与效率试验

本分支基于团队指定提交 `3935c3c`，不改 `run.py`、案例配置或其他分工文件。主视图是本地工作台：素材树／一大两小监看／证据表／共同时间轴。逐帧回放用于复核，不保证广播级实时帧率。

## 运行

按仓库首页安装依赖，再运行：

```sh
python -m streamlit run dashboard.py --server.address 127.0.0.1
python -m unittest discover -s tests -p test_dashboard_review.py
node --test tests/test_dock_tree.cjs # 可选：需要 Node
```

- 初次检出可先读到已提交的分析结果。没有下载画面时，面板明确提示素材未载入；不需要模型缓存、API 或密钥。也可在顶部导入本地录像，先浏览、后检测。偏移符号是「共同时间 = 本地时间 + 偏移」。仅检测共同片段，画面缺失不会复制相邻帧。
- `case07`：点证据表的 `MULTI`，定位 `dash_a` 源帧 72（7.1 s），对应 5.6–7.1 s 模型候选窗口。单视角未过阈值，只是复核线索。分数不是概率。
- `case05`：车辆 → V02 → E003，定位车载 B 的绿灯证据；本例旧版报告不包含双方对象，因此 A、B 分项显示不可用。CARLA 仿真输出，不是现实交通责任鉴定。
- 团队输出优先从 `outputs/team/<case>/<mode>/` 读取。旧专项输出和 MVP 仍可用并标注来源。原时间表和人工校正预览隔离，避免把旧报警、报告投影到新时间表。直接导入的录像可调用已合并的 `fuse_risks`，或者回退 MVP。
- 先下载两案各三路 RGB：

```sh
python dataset.py --scenario Town10HD_type001_subtype0001_scenario00014 --case case07 --view infrastructure/Camera_Front --view ego_vehicle_behind/Camera_Front --view other_vehicle_behind/Camera_Front
python dataset.py --scenario Town03_type001_subtype0001_scenario00024 --case case05 --view infrastructure/Camera_Front --view ego_vehicle_behind/Camera_Front --view other_vehicle_behind/Camera_Front
```

## 视图停靠

素材、各路镜头、证据、事实、车辆、报告以及时间轴（含播放控件）与右侧定位信息都是可移动视图。拖标签到格子中央合成一组；拖到标签栏可插队；拖到四边则横向或纵向分格。移空的格子自动合并，不留下空洞。拖动分隔线可调比例，双击分隔线均分。点标签切换视图；在标签上按方向键可切换同组视图。右上角 ↺ 恢复默认布局。布局保存在当前浏览器中；切换隐藏镜头的证据时，工作台会自动打开该镜头所在工作区和对应标签。

- **跨页布局**：把任一面板标签拖到顶栏的「＋」或空白处，创建独立工作区。直接丢到已有工作区标签可移入该页；悬停片刻会打开目标页，接着拖到指定格子即可精确合组或分格。
- **顶栏操作**：点顶栏标签切换工作区；拖动排序，双击改名。把一个顶栏标签拖进当前页的格子，中间可合组，四边则保留该页的分格结构一起停靠。关闭非默认工作区时，面板移回复核台，不会丢失。
- **定位信息**位于默认时间轴右侧，显示当前镜头、时间码、原始帧及证据来源。它也可单独移到顶栏或放在任意格子；移走信息不影响时间轴和证据跳转。

## 异步试跑与正式试验

旧同步命令仍可用，例如：

```sh
python time_accident_review.py case07 manual --reviewer R01 --comparison comparison_pretrained3_q90.json
```

异步 input manifest 为 UTF-8 JSON：`case_id`、`kind`（`pilot` 或经组长复核的 `formal_candidate`）、`cache_state`、`timeout_s`、`views`（相机 ID 到相对清单的视频路径）和辅助条件使用的 `assistance`（相对路径）。辅助 JSON 含同案例 `case_id`、团队格式的 `sync_log`、`matches`、`detection`，可另存离线机器耗时 `machine_reference_s`。人工条件不读取辅助文件；现场只分发同一素材包，不给参考标签。辅助工作需先在同一媒体、同一剪辑起点下产出，不能直接复用时间定义不同的旧结果。

```sh
python scripts/prepare_dashboard_pilot.py outputs/review/pilot
python time_accident_review.py case07 manual --reviewer R01 --manifest outputs/review/pilot/manifest.json
python time_accident_review.py case07 assisted --reviewer R02 --manifest outputs/review/pilot/manifest.json
python time_accident_review.py score outputs/review/review_sessions.csv --reference outputs/review/pilot/reference.json --output outputs/review/pilot-scored.csv
```

两种条件均由操作者确认偏移、匹配和证据；支持逐路走查、修正、取消和超时。命令行窗口用 OpenCV 原生 GUI，需要桌面和项目的 `opencv-python`，不是 `opencv-python-headless`。键位：`1/2/3` 选路，`A/D` 逐帧，`J/L` 十帧，`O` 输入偏移，`V` 确认车辆对应，`S` 切换联动，回车提交，Esc 取消。较慢的显示或输入同样计入墙钟时间。

**试跑不是结果**：生成器使用真实 case07 录像和人为截取偏移，辅助偏移为测试预置值，不是算法产出的估计；其定位窗口来自已提交 MVP。评分示例的证据范围仅用于验证流程，不是独立事故标注。正式实验先审定候选：

| 候选 | 任务设计 | 正式前需核验 |
| --- | --- | --- |
| case07 | 多视角报警定位与异步重新对齐 | 重新核验接触证据及帧标注，不能把指标代理当事故起始 |
| case05 | 车辆 V02 配对、入路口信号证据 | 复核局部 ID 和跨镜头对应，排除已知误匹配 |
| case08 | 无官方碰撞的干扰对照 | 固定观察窗口与支持「未确认碰撞」的证据要求 |

每个案例由不同复核人分别做两条件；跨案例轮换顺序，同一人不看同一案件两次。采用一样的完成标准、截止时间、素材与匿名 ID 规范。保存所有放弃、失败与超时。机器耗时在当前工具里是本轮缓存读取实测，离线推理耗时单列而不加进总时间；不要把缓存试验称为冷启动推理，冷启动需要合并后的推理入口单独计时。评分按选定相机与源帧范围、偏移误差、匹配集合核对；仅对同案例／同缓存条件、两组均达标的墙钟中位数计算节约率，并同时报告成功与失败总数。不提交任何尚未做的受试者结果。

## 端到端验收补记

- 已独立取证的团队提交：事故检测分支 `6f56780`，证据报告分支 `1125a02`。仅在本地取用两者的实际输出和检测函数，未合并或将队友文件提交到本 PR。
- 共享读取优先使用规范目录；也能读报告分支的 `outputs/team/<case>/<mode>/<route>/{facts,report}.json`，默认优先离线报告。不会交叉使用不同路线的相同证据编号。case05 离线 A/B 报告已在浏览器显示，点击其中 E003 回到车载 B 的原始 F37；B 方资料缺失时保持未定。检测分支报告里 case07 的多视角窗口仍可准确定位原始 F72，固定路侧仅为线索。
- 对官方 CARLA case07 再编码并截取的三路录像，使用仓库 SimpleTAD 权重、PyTorch 2.8.0+cpu / OpenVINO 2026.5.0，从浏览器上传后点击「计算」，用看板分析函数和队友融合入口实际推理。共同区间 0.8–7.3 s；单路分数 0.120，阈值 0.82；多路分数 0.976，阈值 0.92，报警定位车载 A 的剪辑帧 F67（原仿真帧 F72）。浏览器该轮 CPU 窗口推理约 4.97 秒，不含编译、上传或界面响应；这些是模型分数，不是事故概率。
- [自动试跑原始 CSV](../benchmarks/dashboard-review-smoke.csv)与[离线评分](../benchmarks/dashboard-review-smoke-scored.csv)来自 Linux OpenCV 原生窗口在隔离 X 显示下的实际按键回放。两组成功路径均为 F67；另覆盖辅助纠偏、取消和超时。所有行是 `--phase smoke`，不纳入节约率，不是 Windows 真人试跑。

可用 Linux 上带 `xdotool` 的隔离 Xvfb 显示复现。不要在自己的正常桌面显示器运行按键回放：

```sh
python scripts/prepare_dashboard_pilot.py outputs/review/pilot
xvfb-run -a python scripts/run_dashboard_smoke.py outputs/review/pilot --output outputs/review/smoke-local.csv
python time_accident_review.py score outputs/review/smoke-local.csv --reference outputs/review/pilot/reference.json --output outputs/review/smoke-local-scored.csv --phase smoke
```

## 主持人操作单

1. 从上文命令下载 case05 和 case07，再下载 case08 的三路（同样的 `--view` 参数，`--scenario Town03_type001_subtype0002_scenario00024 --case case08`）。运行 `python scripts/prepare_dashboard_pilot.py outputs/review/candidates --case all`。三个候选均已验证可生成，媒体有逐文件 SHA-256。case05 两组可看到相同帧号上的局部车辆 ID；这些标注不等于跨镜头匹配答案。
2. 正式实验前，由未做本轮计时的同学审核所有病例的偏移、证据和匹配参考：case05 审核 V02 配对及绿灯帧；case07 审定真正支持接触判断的区间；case08 审定支持「未确认碰撞」的观察区间。准备好后给参考项注记 `status: independently_reviewed`，按需补 `collision: yes/no/unknown` 和期望匹配集合。暂存模板和测试区间不能直接当正式分数。
3. 使用同一份视频、相同局部 ID 标注和相同上限，主持人留存参考答案及辅助文件，人工组不读辅助 JSON。换成团队**实际运行**的对齐／匹配／建议窗口结果后，才能将清单标成 `formal_candidate`。预置剪辑偏移只用于自动试跑，正式模式会拒绝已标注的预置辅助。复核人记录偏移、车辆对应、最有用的镜头与源帧；按 **C** 在终端记录碰撞判断（`yes`、`no`、`unknown`，不能确认时选 unknown）。
4. 推荐六位匿名复核者，每人按表中的顺序看三个**不同**案例，薄弱条件补采而不改答案。A=辅助，M=手工：

| 复核人 | 第一段 | 第二段 | 第三段 |
| --- | --- | --- | --- |
| R01 | 05 M | 07 A | 08 M |
| R02 | 05 A | 07 M | 08 A |
| R03 | 07 M | 08 A | 05 M |
| R04 | 07 A | 08 M | 05 A |
| R05 | 08 M | 05 A | 07 M |
| R06 | 08 A | 05 M | 07 A |

5. 先让两位同学各做一轮试跑，不计入正式结果；确保计时 CSV、设备差异、冷启动或缓存口径、超时和取消都能还原。再使用 `--phase formal` 做正式采集，指定独立 CSV；结果按案例、同输入、同缓存条件和相同质量标准比较，必须同时报完成率和失败/超时数量。暂未组织真人试跑或正式采集，因此没有效率结论。
