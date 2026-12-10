cmake_minimum_required(VERSION 3.16)

project(gsb_stream_kernel CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

option(GSB_BUILD_TESTS "Build the native test executable" ON)

add_compile_options(-Wall -Wextra -Wpedantic -Wno-unused-parameter)

add_library(gsb_core STATIC
  src/stream_parser.cpp
  src/generator.cpp
  src/json.cpp
)

target_include_directories(gsb_core PUBLIC
  "${CMAKE_CURRENT_SOURCE_DIR}/include"
)

add_executable(gsb tools/gsb_main.cpp)
target_link_libraries(gsb PRIVATE gsb_core)

if(GSB_BUILD_TESTS)
  add_executable(gsb_tests tests/test_core.cpp)
  target_link_libraries(gsb_tests PRIVATE gsb_core)
  enable_testing()
  add_test(NAME gsb_core_unit COMMAND gsb_tests)
endif()

add_custom_target(generate-baseline
  COMMAND gsb generate --out "${CMAKE_CURRENT_SOURCE_DIR}/artifacts/corpus/baseline.xml"
                       --audit "${CMAKE_CURRENT_SOURCE_DIR}/artifacts/corpus/baseline.manifest.json"
                       --scale 1 --seed 20261211
  DEPENDS gsb
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
  COMMENT "Generate the deterministic baseline stream"
)

add_custom_target(generate-triple
  COMMAND gsb generate --out "${CMAKE_CURRENT_SOURCE_DIR}/artifacts/corpus/triple.xml"
                       --audit "${CMAKE_CURRENT_SOURCE_DIR}/artifacts/corpus/triple.manifest.json"
                       --scale 3 --seed 20261211
  DEPENDS gsb
  WORKING_DIRECTORY "${CMAKE_CURRENT_SOURCE_DIR}"
  COMMENT "Generate the deterministic three-times stream"
)
