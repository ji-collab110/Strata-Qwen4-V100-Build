# 构建指南（Windows / V100 / q4_lite）

目标：在 Windows + Tesla V100（sm_70）上编译 [jmnargi/Strata-V100](https://github.com/jmnargi/Strata-V100) 的 q4_lite 引擎，运行 Qwen4-35B-A3B（UD-Q4_K_S）。

## 前置要求

| 组件 | 说明 |
|---|---|
| VS2022 BuildTools | MSVC 14.44.x，含 C++ 工作负载 |
| CUDA Toolkit **12.x** | 实测 12.8.61；CUDA 13 已移除 sm_70，V100 不能用 |
| CMake ≥ 3.24 | 实测 3.31.6 |
| Ninja | 随 VS2022 的 CMake 组件自带即可 |
| Python 3.10+ | 测试脚本用 |

## 1. 获取源码

```powershell
git clone https://github.com/jmnargi/Strata-V100
# llama.cpp 固定 commit（ggml 子树）——STRATA_GGML_DIR 指向它可绕过 FetchContent 网络拉取
git clone https://github.com/ggml-org/llama.cpp
cd llama.cpp
git fetch --depth 1 origin 3cf03257f219afbe7334045ff7c6a06ac68c627d
git checkout FETCH_HEAD
```

> 网络受限时可用镜像中转（我们用 `https://ghproxy.net/` 代理 git 协议成功；tarball 不支持断点续传，优先 git）。

## 2. CMake 崩溃（CMP0125 / 0xC0000409）

### 症状

`cmake` configure 时进程直接消失，退出码 `0xC0000409`（-1073740791），事件日志里**没有任何崩溃记录**（被强杀特征）。崩溃点随代码改动漂移：CUDA 编译器检测、FindCUDAToolkit、ggml 子项目……

### 最小复现

```cmake
cmake_minimum_required(VERSION 3.24)
project(t NONE)
set(T "C:/Windows/System32/cmd.exe")   # 预置一个非空值
find_program(T NAMES cmd)              # 💥 0xC0000409
```

规律：
- `find_program/find_library/find_path/find_file` 命中的结果变量**已有非空且非 NOTFOUND 的值**→ 必崩
- 变量是 `""` 或 `X-NOTFOUND` → 走正常搜索，不崩
- 全新变量 → 不崩
- `cmake_policy(SET CMP0125 OLD)` → 全过；`NEW` → 必崩

3.30.9 同病，排除版本因素。

### 根因

CMP0125（CMake 3.25 引入）的 NEW 行为会对**已设值**做路径规范化探测（`cmCMakePath(...).Absolute(...).Normal()` + `FileExists()`）。在我们机器上这条路径直接栈破坏。

诱因：本机 cmake.exe 进程被安全沙箱注入了 `tsbx.dll`（WorkBuddy 沙箱），疑似钩挂文件 API 导致栈破坏。换干净环境（或排除注入）后请自行验证，但**修复本身在任何环境都是安全的**。

### 三层修复（全部保留，缺一不可）

**① 工程顶部 + `force-cmp0125.cmake` 注入**（覆盖所有 `project()`，含 try_compile 嵌套）：

```cmake
# force-cmp0125.cmake —— 通过 -DCMAKE_PROJECT_INCLUDE_BEFORE 与 -DCMAKE_PROJECT_INCLUDE 同时注入
if(POLICY CMP0125)
  cmake_policy(SET CMP0125 OLD)
endif()
```

```powershell
-DCMAKE_PROJECT_INCLUDE_BEFORE=<path>/force-cmp0125.cmake `
-DCMAKE_PROJECT_INCLUDE=<path>/force-cmp0125.cmake
```

**② ggml 子项目策略修复**（关键！）：

`ggml/CMakeLists.txt` 的 `cmake_minimum_required(VERSION 3.14...3.28)` 会把策略版本重置到 3.28 ——CMP0125 作为 3.25 策略被重置为 **NEW**。而 `CMAKE_PROJECT_INCLUDE` 是在 `project()` **语言启用之后**才执行的，中间的 `find_*` 已经在 NEW 策略下运行。必须在 `project()` 之前补：

```cmake
cmake_minimum_required(VERSION 3.14...3.28)
if(POLICY CMP0125)
  cmake_policy(SET CMP0125 OLD)    # ← 加这一段
endif()
project("ggml" C CXX ASM)
```

**③ CMakeFindBinUtils.cmake 防护**（模块路径：`<cmake>/share/cmake-3.31/Modules/CMakeFindBinUtils.cmake`）：

foreach 工具循环里的 `find_program` 加已设值跳过：

```cmake
if(NOT CMAKE_${_CMAKE_TOOL})
  find_program(CMAKE_${_CMAKE_TOOL} NAMES ...)
endif()
```

### 血泪教训

- `CMAKE_POLICY_DEFAULT_CMP0125=OLD`（`-D` 传参）**无效**——它不作用于 `find_*` 的内部策略判定，只有 `cmake_policy(SET ...)` 有效
- `cmake_minimum_required(VERSION 3.14...3.28)` 这种范围写法在高版本 CMake 上会把策略**重置**到上限（3.28≥3.25 → CMP0125 NEW），任何子项目都可能踩
- 诊断技巧：stdout 走管道有缓冲，崩溃时 `message(STATUS)` 尾部会丢。**面包屑必须 `file(APPEND ...)` 无缓冲写文件**，别信控制台
- CMake 模块可以打补丁插桩（`CMakeDetermineCUDACompiler.cmake`、`CMakeNVCCParseImplicitInfo.cmake`、`FindCUDAToolkit.cmake` 等都插过面包屑），二分定位崩溃点很有效

## 3. configure + build

一键脚本：[scripts/build-q4lite.ps1](../scripts/build-q4lite.ps1)（路径参数化，按需修改顶部变量）。

要点：

```powershell
cmake -S <Strata-V100> -B <build> -G Ninja `
  -DCMAKE_BUILD_TYPE=Release `
  -DCMAKE_CXX_COMPILER=cl `
  -DCMAKE_CUDA_COMPILER=nvcc `
  -DCMAKE_CUDA_HOST_COMPILER=cl `
  -DCMAKE_CUDA_ARCHITECTURES=70 `
  -DCMAKE_PROJECT_INCLUDE_BEFORE=<path>/force-cmp0125.cmake `
  -DCMAKE_PROJECT_INCLUDE=<path>/force-cmp0125.cmake `
  -DSTRATA_GGML_DIR=<path>/llama.cpp `
  -DSTRATA_GEOMETRY=q4_lite `
  -DSTRATA_ENABLE_CUDA=ON `
  -DSTRATA_NATIVE_EXPERTS=ON `
  -DSTRATA_BUILD_TESTS=OFF `
  -DSTRATA_EXPERIMENTAL_SM60=ON

cmake --build <build> --target strata -j 8
```

配置耗时约 68 s，编译 171 个目标全通过。

### Windows 路径坑

- `-D` 参数一律**正斜杠**；反斜杠会被当转义符
- 路径含空格（`C:\Program Files (x86)\...`）建议用 8.3 短路径（`C:/PROGRA~2/MICROS~2/...`），省掉一堆引号转义问题
- rc.exe / mt.exe 如果从 Windows SDK 调不到，复制一份到无空格路径用 `-DCMAKE_RC_COMPILER` / `-DCMAKE_MT_COMPILER` 显式指定
- 继承的超长 PATH（沙箱 shim 等）曾导致 cmake 崩溃，脚本里改用最小 PATH
- MSVC 环境用 `cmd /c "vcvars64.bat && set"` 导入 PATH/INCLUDE/LIB

## 4. 产物

```
build/strata.exe     # ~92 MB，q4_lite 几何，CUDA sm_70
```

验证：

```powershell
.\build\strata.exe --help
```

## 5. 运行

见根 README [运行](../README.md#运行) 一节；测试见 [TEST-RESULTS.md](TEST-RESULTS.md)。
