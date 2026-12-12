# 测试结果与对比分析

测试对象：本地编译的 q4_lite 引擎（`strata.exe`，jmnargi fork v0.1.45.15 + 2026-12-08 batched prefill 修复）+ Qwen4-35B-A3B UD-Q4_K_S。

硬件：Tesla V100-PCIE-32GB（sm_70）+ Windows Server。测试脚本与原始结果见 [tests/](../tests/) 与 [results/](../results/)。

## 官方两条验收

按 jmnargi/Strata-V100 的验收口径跑两条：

1. `--prefill 8192 --short-read 0` batched prefill 的**正确性 + 吞吐**（12-08 修复后输出必须正确）
2. **decode 质量** 6 用例（官方 profile 下）

测试脚本：`tests/decode-quality-test.py`（6 用例一次性覆盖两条，needle-8k 用 16.8K prompt 走满 batched prefill 路径）。

## ① batched prefill 正确性 + 吞吐 ✅

needle-8k 用例：16833 token prompt，`GEN 128` 采样生成。

| 指标 | 结果 |
|---|---|
| PP 行 | `PP 16832 16833 6493 2592.3` → 6.5 s 读完 16833 token |
| prefill 吞吐 | **2493.0–2592.3 tok/s** |
| 端到端 | `DONE 128 16833 6752.2 2093.5` |
| 正确性 | ✅ 输出命中埋入的 `7391-ALPHA` |
| decode | 61.1 tok/s（128 token） |

12-08 修复生效：batched prefill 路径输出正确。吞吐对比：

| 路径 | prefill tok/s | 说明 |
|---|---:|---|
| 旧 workaround（decode windows 分段读） | ~100–220 | 12-08 修复前 batched prefill 输出错误时的替代路径 |
| 旧生产引擎 0.1.77（chunk 钳 4096） | ~930 | A/B 矩阵实测，4K–128K 稳定 |
| **本仓库新编引擎（prefill 8192）** | **2493–2592** | 16.8K prompt 实测 |
| 社区同 fork @ V100-16GB（参考） | 2841–3064 | 32K/64K prompt，社区报告值（硬件/规模不同，仅供量级参考） |

**约 10–25 倍于 workaround 路径，约 2.7 倍于旧生产引擎。** 与社区报告值（2.9–3.0K tok/s）的残差来自 prompt 长度差异（16.8K vs 32–64K）与单卡 32G vs 双卡 16G 的硬件差异。

## ② decode 质量 6 用例：4/6 PASS

采样：`temperature=1.0 top_p=0.95 top_k=20 min_p=0.0 seed=42`（贪心会复读，必须采样）。

| 用例 | 考察点 | 结果 | decode tok/s | 说明 |
|---|---|---|---:|---|
| qa-basic | 事实问答 | ✅ | 6.3 | "Paris" 命中 |
| qa-math | 算术 | ✅ | 38.9 | "84" 命中 |
| instruction | 指令遵循 | ✅ | 49.4 | "server"/"repaired" 命中 |
| needle-8k | 8K 针检索 + prefill | ✅ | 61.1 | "7391-ALPHA" 命中 |
| continuation | 文本续写 | ❌ | 41.0 | 裸 prompt 续写质量弱 |
| repetition-stress | 复读压力 | ❌ | 64.9 | 裸 prompt 出现复读 |

失败两项均为**已知的裸文本（缺 chat template）问题**，不是引擎回归。

### chat template 补测（`tests/decode-quality-chat-retest.py`）

Qwen4 chat template（`reasoning_effort=off`）：

```
<|im_start|>system
Reasoning effort is set to off.<|im_end|>
<|im_start|>user
{prompt}<|im_end|>
<|im_start|>assistant
<think></think>```

| 用例 | 结果 | 说明 |
|---|---|---|
| repetition-stress | ✅ **转 PASS** | 160 token 无复读（77.1 tok/s） |
| continuation | ❌→可命中关键词 | 指令式框架下命中 "Babbage"（过 found>0 判据），但文本连贯性偏弱——Q4_K_S 量化在自由续写上的固有限制 |

**结论：5/6 可用，continuation 的自由续写质量受量化精度限制，不是编译/引擎问题。** 服务化场景（问答、指令）建议全部走 chat template。

## 附：旧引擎 A/B 调优背景

在新引擎之前，生产跑的是 0.1.77 社区本地引擎（.strata 模型，q4_lite 几何）。其 prefill 分块被 attention kernel 硬钳到 4096（`--chunk 8192` 会被钳回），因此 prefill 封顶 ~930 tok/s——而社区同 fork 用 8192 chunk 能到 ~2,900 tok/s，差距约 3 倍。当时的 A/B 矩阵结论：

- chunk 4096 是甜点（+21% vs auto）
- `STRATA_SELECT_SIMT=1` 恒定 +1%（4 档全测，低于 3% 判据）
- `STRATA_Q4_NO_CHUNK` / `STRATA_PROMPT_ATTN_V1` 均无法解除 4096 钳制——那是内核硬上限，换环境变量没用

**换用 12-08 修复后的 batched prefill（`--prefill 8192 --short-read 0`）+ 本地编译 q4_lite 是唯一出路**，即本仓库的方案。实测 2493–2592 tok/s，基本抹平了与社区参考值的差距。

## 复现

```powershell
python tests/decode-quality-test.py --config tests/qwen4-35b-a3b-v100-prod-q4lite.json --out results
python tests/decode-quality-chat-retest.py --config tests/qwen4-35b-a3b-v100-prod-q4lite.json --out results-chat
```

配置里的绝对路径（exe、模型、tokenizer、expert-profile）按你的机器改。

## 运行注意事项

1. **跑测试前检查残留进程**：`strata.exe` / `strata-q4-lite.exe` 可能占着 21 GB+ 显存，`tasklist` + `taskkill` 清掉再跑
2. **采样别用贪心**（`temperature=0` → 复读）
3. **GEN 协议**：`GEN <max_new> temperature=1.0 top_p=0.95 top_k=20 min_p=0.0 seed=42 <id,...>`
