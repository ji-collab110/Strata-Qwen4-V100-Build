# ggml/CMakeLists.txt 策略修复

llama.cpp 的 `ggml/CMakeLists.txt`（本项目用 commit `3cf03257` 的 ggml 子树）。

## 背景

`cmake_minimum_required(VERSION 3.14...3.28)` 的范围写法：在 CMake ≥ 3.28 上会把策略版本**重置**到 3.28。CMP0125 是 3.25 引入的策略——3.28 的策略集把它置为 **NEW**（崩溃行为）。

更隐蔽的是时序：`CMAKE_PROJECT_INCLUDE` 是在 `project()` **语言启用之后**执行的，而 `project("ggml" C CXX ASM)` 启用 ASM/C/CXX 的过程中就会走 `CMakeFindBinUtils` 的 `find_program`——那时 CMP0125 已经是 NEW，已设变量一命中就崩。症状是 ggml 的面包屑（`project() done`）一条都没打印。

## 修改

在 `cmake_minimum_required` 之后、`project()` 之前显式设 OLD：

```cmake
cmake_minimum_required(VERSION 3.14...3.28) # for add_link_options and implicit target directories.

if(POLICY CMP0125)
  cmake_policy(SET CMP0125 OLD)   # ← 加这一段：project() 语言启用期间 find_* 也要 OLD
endif()

project("ggml" C CXX ASM)
```

## 触发条件

任何 `cmake_minimum_required(VERSION <低>...<高>)` 且高版本 ≥ 3.25 的子项目，都会在自己的 `project()` 把 CMP0125 重置为 NEW。如果父工程靠 `CMAKE_PROJECT_INCLUDE*` 防护，必须注意它在语言启用**之后**才生效——所以子项目自己的 `project()` 之前必须补设。这也是三层修复里第 ② 层存在的原因。
