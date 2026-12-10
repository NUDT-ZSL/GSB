cmake_minimum_required(VERSION 3.16)

if(NOT DEFINED CMAKE_CXX_COMPILER AND NOT "$ENV{CXX}" AND EXISTS "/usr/bin/g++-15")
    set(CMAKE_CXX_COMPILER "/usr/bin/g++-15" CACHE FILEPATH "C++ compiler" FORCE)
endif()

project(interval_kernel LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_compile_options(-Wall -Wextra -Wpedantic)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    add_compile_options(-march=native)
endif()

include(CheckIPOSupported)
check_ipo_supported(RESULT ivk_ipo_supported OUTPUT ivk_ipo_error)
if(ivk_ipo_supported)
    set(CMAKE_INTERPROCEDURAL_OPTIMIZATION_RELEASE ON)
endif()

add_library(ivk_core STATIC
    src/parser.cpp
    src/kernel.cpp
    src/output.cpp
    src/reconcile.cpp
)
target_include_directories(ivk_core PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/include")
target_compile_options(ivk_core PRIVATE
    $<$<CONFIG:Release>:-O3>
    $<$<CONFIG:RelWithDebInfo>:-O2>
)

add_executable(interval-kernel tools/cli_main.cpp)
target_link_libraries(interval-kernel PRIVATE ivk_core)
target_compile_options(interval-kernel PRIVATE
    $<$<CONFIG:Release>:-O3>
    $<$<CONFIG:RelWithDebInfo>:-O2>
)

add_executable(interval-bench tools/bench_main.cpp)
target_link_libraries(interval-bench PRIVATE ivk_core)
target_compile_options(interval-bench PRIVATE
    $<$<CONFIG:Release>:-O3>
    $<$<CONFIG:RelWithDebInfo>:-O2>
)

add_executable(interval-tests tests/test_kernel.cpp)
target_link_libraries(interval-tests PRIVATE ivk_core)

enable_testing()
add_test(NAME interval_kernel_unit_tests COMMAND interval-tests)
