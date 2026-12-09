# 第三方依赖与数据

| 依赖 | 本次使用 | 许可证或数据状态 |
|---|---|---|
| [DeepAccident](https://deepaccident.github.io/download.html) | Mini 中原始仿真 RGB 与同步帧索引；论文注明 10 Hz | 按官方发布页取得数据，提交包不分发原始数据 |
| [Ultralytics](https://github.com/ultralytics/ultralytics) | 8.4.215，YOLOv8n 预训练权重与 BoT-SORT API | 仓库采用 AGPL-3.0；另有商业授权 |
| [OpenVINO](https://github.com/openvinotoolkit/openvino) | 2026.5.0，CPU 推理 | Apache-2.0 |
| [vehicle-reid-0001](https://docs.openvino.ai/2023.3/omz_models_model_vehicle_reid_0001.html) | Open Model Zoo 官方 ONNX，RGB 208×208 输入，512 维描述符 | MIT，Copyright (c) 2018 Kaiyang Zhou |
| [OpenCV](https://github.com/opencv/opencv) · [SciPy](https://github.com/scipy/scipy) | 图像、视频、HSV 与一对一分配 | Apache-2.0、BSD-3-Clause |
| [llama.cpp](https://github.com/ggml-org/llama.cpp/releases/tag/b12858) · [Qwen3-VL-2B-Instruct-GGUF](https://huggingface.co/Qwen/Qwen3-VL-2B-Instruct-GGUF) | Windows CPU server、本地 Q4_K_M 文本权重及 Q8_0 视觉投影 | MIT、Apache-2.0 |
| [DeepSeek API](https://api-docs.deepseek.com/) | `deepseek-flash` 文本报告与 JSON 校验 | 在线服务，密钥留在本地 |

TADS、TSDA、Supervision 和 Open Model Zoo MTMC Demo 用作方案参考；运行代码直接使用上述组件和自行编写的有向线段判断。

ReID 文件的 SHA-384 与官方 `model.yml` 核对一致，为 `0515ce72f653c39780d5b87dfed7255d396dd2b1e8b6e91fbaacdfad1da189166343157273c02f3b0fede3050ef7abb7`。

事故实验增加 [Simple-TAD](https://github.com/tue-mps/simple-tad) 的官方 Python 推理模型定义以及 [DoTA VideoMAE-S 检查点](https://huggingface.co/tue-mps/simple-tad/tree/main/models/Finetune_DoTA)。本地保留上游 LICENSE 和 NOTICE，遵循上游 CC BY-NC 4.0 及各组件适用的许可证。官方 LFS SHA-256 为 `1a80add75ba7341f519c7bff1b86cec1e405bcb0c364cf32e77f6668467f1619`，下载后核对一致。检查点经 OpenVINO 转换后在 CPU 实际推理。

## 核心权重与可选 Qwen 权重的 SHA-256

| 文件 | SHA-256 |
|---|---|
| simpletad-verified.pth | 1a80add75ba7341f519c7bff1b86cec1e405bcb0c364cf32e77f6668467f1619 |
| vehicle-reid.onnx | 4aaad3e5db648618b0df3d2ff21c61323985ff9e50194c3d2edd4fb87c92d91f |
| yolov8n.pt | f59b3d833e2ff32e194b5bb8e08d211dc7c5bdf144b90d2c8412c47ccfc83b36 |
| qwen-modelscope.gguf | 089d75c52f4b7ffc56ba998ffc50aae89fcafc755f9e7208aacca281dca6c2ae |
| mmproj-modelscope.gguf | f9a68fabba69c3b81e153367b2c7521030b0fa8bb0de400c9599c8e6725f9c82 |

YOLOv8n 权重来自 [Ultralytics 官方资产](https://github.com/ultralytics/assets/releases/tag/v8.4.0)。Qwen 两个 GGUF 文件由 [Qwen 官方发布](https://modelscope.cn/models/Qwen/Qwen3-VL-2B-Instruct-GGUF)。对应许可文本见 [weights/licenses/](weights/licenses/) 和 [Simple-TAD 的 LICENSE、NOTICE](weights/simple-tad-code/)。
