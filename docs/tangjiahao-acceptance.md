# 唐嘉豪 · 事故检测与视频评测交付验收

2026-12-14 ｜ feat/tangjiahao-detection-benchmark ｜ 基于 MVP 3935c3c

## 验收结论

个人分支已完成离线评测、共享报警接口与看板分支数据核对。7 项单测通过。合并后的浏览器操作、其他成员的统一身份与报告跳转仍由组长验收。数据全部来自 DeepAccident 的 CARLA 仿真。论文与 PPT 使用下表时须标注样本范围。

|评测范围|固定监控|时间一致性融合|变化|
|---|---:|---:|---:|
|MVP 20 段|13/20|14/20|+1|
|test_01 新增 20 段|14/20|15/20|+1|
|val_01 验证 20 段|11/20|15/20|+4|
|test_02 留出 20 段|15/20|14/20|−1|
|全部 80 段正确率|53/80（66.25%）|58/80（72.50%）|+6.25 个百分点|
|事故召回|20/38|24/38|+4|
|误报|9/42|8/42|−1|
|可见碰撞定位 ±0.5 秒|7/14|9/14|+2|
|片尾代理定位 ±0.5 秒|4/13|7/13|+3|

同批数据的 MVP 三路最高分判对 56/80。时间一致性融合相对单路纠正 12 段、退化 7 段、正确性不变 61 段。全量含验证集，留出集的误报由 2 增至 3，尚不能证明稳定提升。case06 的固定峰经折扣后漏报，case33 的车载孤立峰折扣后仍误报。具体分数见[历史分析和六段回放命令](tangjiahao-detection-benchmark.md)。

## 数据取得与复现范围

[80 段清单](../benchmarks/tangjiahao_expanded_manifest.json) · [独立参考](../benchmarks/tangjiahao_expanded_references.json) · [逐例原帧盘点](../outputs/tangjiahao-expanded-benchmark/availability.csv) · [完整评分](../outputs/tangjiahao-expanded-benchmark/benchmark.csv)

|分包|纳入段数|三路原帧齐全|模型分数齐全|本地缺原帧|
|---|---:|---:|---:|---:|
|Mini 旧样本|20|5|20|15|
|test_01|20|20|20|0|
|val_01|20|20|20|0|
|test_02|20|20|20|0|

新增三个分包分别有 16、13、16 组合格配对，各取 10 组，未选 15 组。入选新增 60 段共 14,187 张 RGB，无法取得 0 段。旧样本 15 段本次补取受 Google Drive 下载限额阻断，使用仓库分数复算。盘点按路径及文件非空统计。探索性 val_02 有 13 组合格配对，拟取 12 组共 24 段，采集提前中止，完整取得 0 段，单独排除。普通负例见 case102，近冲突见 case104、306、308。官方入口和归档文件名随清单提供。

case07 既有[原帧重新推理记录](../outputs/tangjiahao-rerun-v1/verification.json)显示三路最大分差均为 0。本次按已存模型输出复算。10 FPS、16 帧窗口、8 帧步长，末窗补齐。按 MVP 异场景负例 Q90 标定，各模式阈值、相机、耗时和原始帧详见 benchmark.json。CSV 每段四行，筛选 policy=consensus 后按 mode 分组，禁止重复计入 mv_max。

## 可见时间复核

14 段可见参考中本轮由助手逐帧复核新增 4 段，尚未经第二人独立签认。以相邻帧中可见接触与姿态变化估计冲击帧，10 FPS 下存在离散误差。另有 13 段用片尾代理，11 段只参与分类。命中要求报警且窗口终点距参考不超过 0.5 秒。原 320 行分类、分数及窗口逐项一致。

|案例|复核相机和帧|可见时间|判读|
|---|---|---:|---|
|case113|路侧 53|5.2 秒|黑车抵达红车侧面，随后红车倾斜。多路恢复报警。|
|case117|车载 B 39|3.8 秒|横穿车辆触及前车左侧，前车偏转。两者命中。|
|case209|路侧 50|4.9 秒|警车和消防车相接，车身随即偏移。两者命中。|
|case213|车载 B 81|8.0 秒|消防车抵至深色车侧面，后者侧倾。两者均漏报。|

答辩六段按互补性选取。case07、113 展示补漏，case102、106 展示两类误报排除，case107 展示片尾代理定位，case118 展示退化。case113 的新可见时间用于本表，历史 40 段表保留旧口径。

## 联调与稳定性

[看板测试记录](../outputs/tangjiahao-expanded-benchmark/dashboard_check.json)使用曲懿涵分支 e55f889 的原始代码，在临时目录将检测文件放入看板支持的 outputs/tangjiahao-benchmark 目录。80 段按相同参数重新调用 fuse_risks，逐项比对评测和看板读取结果。Streamlit AppTest 以证据索引设置选中状态，核对组件数据中 case07 单路未报、多路报警，车载 A 第 57–72 帧、5.6–7.1 秒，三路均返回第 72 帧图像。未模拟前端鼠标点击。看板本地导入默认阈值与逐例 Q90 不同，联调须传相同参数。

[相邻窗口抑制实验](../outputs/tangjiahao-expanded-benchmark/temporal_check.json)仅对单路未报而多路报警的候选检查同期其他机位或相邻 0.4–0.8 秒窗口的支持分。只用 val_01 选择门限，按准确率、召回、较低门限依次择优。0、0.2、0.4、0.6 均为 15/20，0.8 漏掉 case203、207，降到 13/20。保留门限 0，test_02 仍为 14/20。未更改线上融合逻辑。

## 复跑

Windows、Python 3.12.16、CPU PyTorch 2.8、OpenVINO 2026.5、Streamlit 1.68。仓库根目录执行，前四条仅需已有分数。最后的联调需要看板 Git 对象、case07 原帧及仓库已有的 events.json。Google Drive 限额期间可给 dataset.py 增加 --archive 和本地官方 Mini ZIP 路径。

```powershell
python evaluate_accidents.py --manifest benchmarks/tangjiahao_expanded_manifest.json --output outputs/tangjiahao-expanded-benchmark
python calibrate_accidents.py --manifest benchmarks/tangjiahao_expanded_manifest.json --output outputs/tangjiahao-calibration
python evaluate_temporal_support.py
python -m unittest discover -s tests -v
git fetch origin feat/quyihan-dashboard-review
# 本地没有 case07 时再执行下一条
python dataset.py --manifest benchmarks/tangjiahao_expanded_manifest.json --select case07
python verify_detection_delivery.py
```
