# Strata-Qwen4-V100-Build

在 **Tesla V100-32G（sm_70）** 上本地编译 [jmnargi/Strata-V100](https://github.com/jmnargi/Strata-V100) 引擎（q4_lite 几何）运行 **Qwen4-35B-A3B（UD-Q4_K_S）** 的完整记录：构建方法、踩坑笔记、基准测试与验收结果。

> 上游项目：[jmnargi/Strata-V100](https://github.com/jmnargi/Strata-V100)（V100 社区 fork）· 原始项目：[Niko1221/Strata](https://github.com/Niko1221/Strata)
> 感谢 Niko 与 Strata 贡献者们打下的基础，以及 jmnargi fork 对 Volta（sm_70）的持续维护。

## 这个仓库是什么

2026-12-12 在一台 Windows Server + Tesla V100-32G 机器上，为 Qwen4-35B-A3B（Unsloth UD-Q4_K_S 量化）编译并验收了 Strata 的 q4_lite 本地引擎。过程里踩了几个大坑（最狠的一个让 CMake 必崩），修完之后拿到了比旧引擎高一个数量级的 prefill 吞吐。

仓库沉淀了全部可复用的东西：

- **构建脚本与补丁**——一键复现编译，含 CMake 崩溃的三层修复
- **踩坑笔记**——CMP0125 策略崩溃的完整诊断与结论
- **测试脚本与结果**——batched prefill 正确性 + 吞吐、decode 质量 6 用例验收

**不含**模型权重（144 GB，自己去 Hugging Face 下）和 92 MB 的引擎二进制（见[构建](#构建)一节，编译只需几分钟）。

## 环境

| 项目 | 版本/型号 |
|---|---|
| GPU | Tesla V100-PCIE-32GB（sm_70） |
| OS | Windows Server（x64） |
| 源码 | [jmnargi/Strata-V100](https://github.com/jmnargi/Strata-V100) v0.1.45.15（含 2026-12-08 batched prefill 修复） |
| llama.cpp | commit `3cf03257`（ggml 子树） |
| 编译器 | MSVC 14.44（VS2022 BuildTools）+ CUDA 12.8 |
| CMake / Ninja | 3.31.6 / 1.12 |
| 模型 | Qwen4-35B-A3B UD-Q4_K_S（pack-trunk40 + trunk40.gguf + PLE 表） |

注意：**CUDA 13 不再支持 sm_70**，V100 必须用 CUDA 12.x 工具链（上游 README 亦有说明）。

## 构建

完整步骤与踩坑记录见 **[docs/BUILD.md](docs/BUILD.md)**。核心命令（Windows）：

```powershell
# 1. 准备源码
git clone https://github.com/jmnargi/Strata-V100
git clone --depth 1 https://github.com/ggml-org/llama.cpp
cd llama.cpp && git fetch --depth 1 origin 3cf03257f219afbe7334045ff7c6a06ac68c627d && git checkout FETCH_HEAD

# 2. 应用补丁（三处，见 docs/BUILD.md）
#    - patches/force-cmp0125.cmake → 通过 -DCMAKE_PROJECT_INCLUDE_BEFORE/-DCMAKE_PROJECT_INCLUDE 注入
#    - CMakeFindBinUtils.cmake 加 find_program 防护（patches/ 里有说明）
#    - ggml/CMakeLists.txt 的 cmake_minimum_required 之后设 CMP0125 OLD

# 3. configure + build（脚本见 scripts/build-q4lite.ps1）
cmake -S Strata-V100 -B build -G Ninja \
  -DCMAKE_PROJECT_INCLUDE_BEFORE=<path>/force-cmp0125.cmake \
  -DCMAKE_PROJECT_INCLUDE=<path>/force-cmp0125.cmake \
  -DSTRATA_GGML_DIR=<path>/llama.cpp \
  -DSTRATA_GEOMETRY=q4_lite \
  -DSTRATA_ENABLE_CUDA=ON -DSTRATA_NATIVE_EXPERTS=ON \
  -DSTRATA_EXPERIMENTAL_SM60=ON -DCMAKE_CUDA_ARCHITECTURES=70
cmake --build build --target strata -j 8
```

产出：`build/strata.exe`（约 92 MB，Release，171 个目标全通过）。

### 如果你被 CMake 0xC0000409 崩溃卡住

这是本项目最大的坑：`find_*` 命中已设非空变量时 CMake 必崩（栈破坏，事件日志无记录）。根因与修复（`cmake_policy(SET CMP0125 OLD)`）见 [docs/BUILD.md#cmake-崩溃-cmp0125-0xc0000409](docs/BUILD.md)。如果你的环境里 cmake.exe 被安全软件注入了 DLL（我们这里是沙箱 `tsbx.dll`），大概率也会碰到。

## 运行

引擎是 `--serve` 模式（stdin/stdout 的 GEN 协议），官方配套 `serve/server.py` 提供 OpenAI 兼容 API + Web UI：

```powershell
python serve/server.py --engine strata --config config.json --port 8092 --open
```

配置文件（`exe / args / cwd / tokenizer / model_name` 格式）见 [tests/qwen4-35b-a3b-v100-prod-q4lite.json](tests/qwen4-35b-a3b-v100-prod-q4lite.json)，按你的实际路径改。

官方生产 profile：

```
--prefill 8192 --short-read 0 --spec 4 --kv int8 --ple-io ram --expert-cache 3000 --vram-reserve-mib 512
env: STRATA_NO_ARENA_THP=1 STRATA_HC_V100=1 STRATA_QFUSE=1 STRATA_SELECT_SIMT=1
```

采样参数（贪心会复读，必须采样）：`temperature=1.0 top_p=0.95 top_k=20 min_p=0.0`。

## 测试结果

完整数据与分析见 **[docs/TEST-RESULTS.md](docs/TEST-RESULTS.md)**。摘要：

### ① batched prefill（`--prefill 8192 --short-read 0`）✅

needle-8k 用例，16833 token prompt：

| 指标 | 数值 |
|---|---|
| prefill 吞吐 | **2493–2592 tok/s**（PP 16833 tokens，6.5–6.8 s） |
| 输出正确性 | ✅ 命中 "7391-ALPHA"（12-08 修复生效） |
| 对比旧路径 | 旧 workaround ~100–220 tok/s，提升约 **10–25 倍** |

### ② decode 质量验收（6 用例）4/6 PASS

| 用例 | 结果 | decode tok/s |
|---|---|---|
| qa-basic | ✅ | 6.3 |
| qa-math | ✅ | 38.9 |
| instruction | ✅ | 49.4 |
| needle-8k | ✅ | 61.1 |
| continuation | ❌（缺 chat template） | 41.0 |
| repetition-stress | ❌（缺 chat template） | 64.9 |

加 chat template 重测：repetition-stress 转 ✅（无复读）；continuation 命中关键词但文本质量偏弱（Q4_K_S 量化在自由续写上的固有限制）。

## 目录结构

```
├── docs/
│   ├── BUILD.md            # 构建指南 + CMP0125 踩坑全记录
│   └── TEST-RESULTS.md     # 测试方法、数据、对比分析
├── patches/
│   ├── force-cmp0125.cmake            # 注入每个 project() 强制 CMP0125 OLD
│   ├── CMakeFindBinUtils-guard.md     # find_program 防护补丁说明
│   └── ggml-cmakelists-policy.md      # ggml 子项目策略修复说明
├── scripts/
│   ├── build-q4lite.ps1    # 一键构建脚本（参数化路径）
│   ├── start-strata.bat    # 桌面启动器（API + Web UI，改路径即可用）
│   └── stop-strata.bat     # 配套停止脚本
├── tests/
│   ├── decode-quality-test.py         # 6 用例 decode 质量验收
│   ├── decode-quality-chat-retest.py  # chat template 补测
│   └── qwen4-35b-a3b-v100-prod-q4lite.json
└── results/
    ├── summary.json        # 6 用例原始结果
    └── summary-chat.json   # chat template 补测结果
```

## 注意点（TL;DR）

1. **CMake 3.25+ 的 CMP0125 问题**：`find_*` 对已设非空变量会走路径规范化探测，在我们环境必崩。必须显式 `cmake_policy(SET CMP0125 OLD)`——`-DCMAKE_POLICY_DEFAULT_CMP0125=OLD` 传参**无效**。详见 BUILD.md。
2. **ggml 子项目会重置策略版本**：`cmake_minimum_required(VERSION 3.14...3.28)` 把 CMP0125 重置回 NEW。修复要在 ggml 的 `project()` 之前补设 OLD。
3. **CUDA 12.x 才能编 sm_70**。
4. **必须用 batched prefill**（`--prefill 8192 --short-read 0`），12-08 修复后输出正确；旧 workaround 慢 10–25 倍。
5. **采样别用贪心**：`temperature=0` 会复读，官方 profile 用 `temperature=1.0 top_p=0.95 top_k=20`。
6. **decode 测试要带 chat template**，否则 repetition-stress 失败、continuation 质量差。

## License

MIT（见 [LICENSE](LICENSE)）。上游项目遵循其各自许可证。
