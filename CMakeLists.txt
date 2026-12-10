cmake_minimum_required(VERSION 3.16)

project(pollinator_kernel CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_compile_options(-Wall -Wextra -Wpedantic -Wno-unused-parameter)

add_library(pollinator_core STATIC
  src/ledger.cpp
  src/estimator.cpp
  src/tiers.cpp
  src/generator.cpp
  src/report.cpp
)

target_include_directories(pollinator_core PUBLIC
  "${CMAKE_CURRENT_SOURCE_DIR}/include"
)

add_executable(pollinator tools/cli_main.cpp)
target_link_libraries(pollinator PRIVATE pollinator_core)

add_executable(pollinator_tests tests/test_core.cpp)
target_link_libraries(pollinator_tests PRIVATE pollinator_core)

enable_testing()
add_test(NAME pollinator_core_unit COMMAND pollinator_tests)

add_custom_target(generate-baseline
  COMMAND pollinator generate --out "${CMAKE_CURRENT_SOURCE_DIR}/artifacts/corpus/baseline" --seed 20261211 --scale 1
  DEPENDS pollinator
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
  COMMENT "Generate deterministic baseline pollinator ledger"
)

add_custom_target(generate-triple
  COMMAND pollinator generate --out "${CMAKE_CURRENT_SOURCE_DIR}/artifacts/corpus/triple" --seed 20261211 --scale 3
  DEPENDS pollinator
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
  COMMENT "Generate deterministic triple-scale pollinator ledger"
)
