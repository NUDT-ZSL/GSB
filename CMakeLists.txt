cmake_minimum_required(VERSION 3.20)
project(wetland_acoustic_diagnostics LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_compile_options(-Wall -Wextra -Wpedantic -Wno-unused-parameter)
if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU" OR CMAKE_CXX_COMPILER_ID STREQUAL "Clang")
  add_compile_options(-O3 -DNDEBUG)
endif()

include(FetchContent)
if(NOT TARGET GTest::gtest_main)
  FetchContent_Declare(
    googletest
    URL https://github.com/google/googletest/archive/refs/tags/v1.15.2.tar.gz
    DOWNLOAD_EXTRACT_TIMESTAMP TRUE
  )
  set(gtest_force_shared_crt ON CACHE BOOL "" FORCE)
  FetchContent_MakeAvailable(googletest)
endif()

add_library(acoustic_core STATIC
  src/csv.cpp
  src/stats.cpp
  src/generator.cpp
  src/diagnostic.cpp
  src/diagnostic_json.cpp
)
target_include_directories(acoustic_core PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)

add_executable(acoustic_diagnose apps/diagnose.cpp)
target_link_libraries(acoustic_diagnose PRIVATE acoustic_core)

add_executable(acoustic_baseline apps/baseline.cpp)
target_link_libraries(acoustic_baseline PRIVATE acoustic_core)

add_executable(acoustic_gen apps/generate.cpp)
target_link_libraries(acoustic_gen PRIVATE acoustic_core)

add_executable(acoustic_tests tests/test_core.cpp)
target_link_libraries(acoustic_tests PRIVATE acoustic_core GTest::gtest_main)

enable_testing()
add_test(NAME acoustic_unit_tests COMMAND acoustic_tests)
