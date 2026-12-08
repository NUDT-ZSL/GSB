cmake_minimum_required(VERSION 3.20)
project(gsb_frame_kernel LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_library(gsb_frame_core STATIC
  src/attribution.cpp
  src/framer.cpp
  src/fast_kernel.cpp
  src/baseline_kernel.cpp
)
target_include_directories(gsb_frame_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  target_compile_options(gsb_frame_core PRIVATE -Wall -Wextra -Wpedantic)
endif()

add_executable(gsb-gen src/generator.cpp)
target_link_libraries(gsb-gen PRIVATE gsb_frame_core)

add_executable(gsb-bench src/bench.cpp)
target_link_libraries(gsb-bench PRIVATE gsb_frame_core)

add_executable(gsb-conformance src/conformance.cpp)
target_link_libraries(gsb-conformance PRIVATE gsb_frame_core)

enable_testing()
add_test(NAME unit_conformance COMMAND gsb-conformance unit)
