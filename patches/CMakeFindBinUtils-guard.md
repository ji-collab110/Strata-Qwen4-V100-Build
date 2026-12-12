# CMakeFindBinUtils.cmake 防护补丁

CMake 3.31.6 模块路径：`<cmake-root>/share/cmake-3.31/Modules/CMakeFindBinUtils.cmake`

## 背景

`CMakeFindBinUtils` 在编译器检测阶段被 `CMakeDetermine<CUDA|C|CXX|ASM>Compiler.cmake` 反复 include，foreach 循环对 `CMAKE_LINKER / CMAKE_AR / CMAKE_MT` 等工具调 `find_program`。当结果变量已有非空值且 CMP0125=NEW 时触发 0xC0000409 崩溃（见 docs/BUILD.md）。

## 修改

在 foreach 循环内、`find_program` 之前加已设值跳过（`file(APPEND)` 是诊断面包屑，可不要）：

```cmake
# 原来：
find_program(CMAKE_${_CMAKE_TOOL} NAMES ${_CMAKE_${_CMAKE_TOOL}_FIND_NAMES})

# 改为：
if(NOT CMAKE_${_CMAKE_TOOL})
  find_program(CMAKE_${_CMAKE_TOOL} NAMES ${_CMAKE_${_CMAKE_TOOL}_FIND_NAMES})
endif()
```

## 为什么三层修复里它仍不可省

`force-cmp0125.cmake` 靠 `CMAKE_PROJECT_INCLUDE_BEFORE`/`CMAKE_PROJECT_INCLUDE` 注入，覆盖正常项目；但个别模块在 project() 之外的时机 include 时（或与第 ② 层 ggml 策略重置叠加时），这层防护是最后保险。三处全上，configure 一次通过（68 s，含 ggml 子项目 7 个面包屑全跑满）。

## 提示

- 若你的 CMake 版本不同，模块行号可能不同，按 `find_program` 关键字搜
- 这是对 CMake 安装目录的全局修改（影响该机器所有 CMake 项目），但 `if(NOT ...)` 跳过逻辑是无损的——行为等价于 CMake 官方该有的短路
