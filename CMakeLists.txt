cmake_minimum_required(VERSION 3.20)
project(nightpatrol LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

include(CheckIPOSupported)
check_ipo_supported(RESULT nightpatrol_ipo_supported)
if(nightpatrol_ipo_supported)
  set(CMAKE_INTERPROCEDURAL_OPTIMIZATION_RELEASE ON)
  set(CMAKE_INTERPROCEDURAL_OPTIMIZATION ON)
endif()

option(NIGHTPATROL_BUILD_TESTS "Build GoogleTest unit tests" ON)
option(NIGHTPATROL_NATIVE "Optimize for the build machine" OFF)

if(EXISTS "/tmp/gtest-local/usr/lib/cmake/GTest/GTestConfig.cmake")
  list(APPEND CMAKE_PREFIX_PATH "/tmp/gtest-local/usr")
endif()

add_library(nightpatrol_core
  src/json.cpp
  src/expression.cpp
  src/batch.cpp
  src/evaluator.cpp
  src/query.cpp
  src/reconcile.cpp
  src/runtime.cpp
)

target_include_directories(nightpatrol_core PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)

target_compile_options(nightpatrol_core PRIVATE
  -O3
  -Wall
  -Wextra
  -Wpedantic
  -Wno-unused-parameter
)

if(NIGHTPATROL_NATIVE)
  target_compile_options(nightpatrol_core PRIVATE -march=native)
endif()

add_executable(nightpatrol tools/cli_main.cpp)
target_link_libraries(nightpatrol PRIVATE nightpatrol_core)
target_compile_options(nightpatrol PRIVATE -O3 -Wall -Wextra)
if(NIGHTPATROL_NATIVE)
  target_compile_options(nightpatrol PRIVATE -march=native)
endif()

add_executable(nightpatrol_bench tools/bench_main.cpp)
target_link_libraries(nightpatrol_bench PRIVATE nightpatrol_core)
target_compile_options(nightpatrol_bench PRIVATE -O3 -Wall -Wextra)
if(NIGHTPATROL_NATIVE)
  target_compile_options(nightpatrol_bench PRIVATE -march=native)
endif()

if(NIGHTPATROL_BUILD_TESTS)
  find_package(GTest CONFIG QUIET)
  if(NOT GTest_FOUND)
    find_package(GTest MODULE QUIET)
  endif()
  if(NOT GTest_FOUND)
    include(FetchContent)
    FetchContent_Declare(googletest
      URL https://github.com/google/googletest/archive/refs/tags/v1.17.0.tar.gz
    )
    set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)
    FetchContent_MakeAvailable(googletest)
  endif()

  enable_testing()
  add_executable(nightpatrol_tests tests/test_core.cpp)
  target_link_libraries(nightpatrol_tests PRIVATE
    nightpatrol_core
    GTest::gtest
    GTest::gtest_main
  )
  target_compile_options(nightpatrol_tests PRIVATE -Wall -Wextra)
  add_test(NAME nightpatrol_core COMMAND nightpatrol_tests)
endif()
