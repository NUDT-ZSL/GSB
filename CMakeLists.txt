cmake_minimum_required(VERSION 3.16)

if(NOT CMAKE_CXX_COMPILER AND EXISTS "/usr/bin/g++")
  set(CMAKE_CXX_COMPILER "/usr/bin/g++" CACHE FILEPATH "C++ compiler" FORCE)
endif()

project(controlnet_ingest VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

option(CN_BUILD_TESTS "Build the CTest suite" ON)

# Prefer the system Expat development package.  The runtime image used for the
# feedback run carries libexpat.so.1 but not its headers, so the headers are
# vendored as a build-time fallback.  The parser still links the system runtime.
find_path(CN_EXPAT_INCLUDE_DIR expat.h)
if(NOT CN_EXPAT_INCLUDE_DIR)
  set(CN_EXPAT_INCLUDE_DIR "${CMAKE_CURRENT_SOURCE_DIR}/third_party/expat")
endif()

find_library(CN_EXPAT_LIBRARY NAMES expat libexpat.so.1 libexpat)
if(NOT CN_EXPAT_LIBRARY AND EXISTS "/usr/lib/x86_64-linux-gnu/libexpat.so.1")
  set(CN_EXPAT_LIBRARY "/usr/lib/x86_64-linux-gnu/libexpat.so.1")
endif()
if(NOT CN_EXPAT_LIBRARY)
  message(FATAL_ERROR "Expat runtime library was not found")
endif()

add_library(cn_core
  src/json_writer.cpp
  src/generator.cpp
  src/parser.cpp
)

target_include_directories(cn_core PUBLIC
  "${CMAKE_CURRENT_SOURCE_DIR}/include"
  "${CN_EXPAT_INCLUDE_DIR}"
)
target_link_libraries(cn_core PUBLIC "${CN_EXPAT_LIBRARY}")
target_compile_options(cn_core PRIVATE -Wall -Wextra -Wpedantic -Wshadow)
if(CMAKE_SYSTEM_PROCESSOR MATCHES "x86_64|amd64|aarch64|arm64")
  target_compile_options(cn_core PRIVATE -O3 -march=native)
endif()

add_executable(controlnet src/main.cpp)
target_link_libraries(controlnet PRIVATE cn_core)

# Harnesses from earlier variants use these names.  Keep real binaries rather
# than symlinks so every alias works in a copied build directory.
add_executable(control_net_ingest src/main.cpp)
target_link_libraries(control_net_ingest PRIVATE cn_core)
add_executable(gsb_controlnet src/main.cpp)
target_link_libraries(gsb_controlnet PRIVATE cn_core)

if(CN_BUILD_TESTS)
  enable_testing()
  add_executable(cn_tests tests/test_core.cpp)
  target_link_libraries(cn_tests PRIVATE cn_core)
  add_test(NAME controlnet_core COMMAND cn_tests)
  add_test(NAME controlnet_smoke COMMAND controlnet selftest)
endif()

install(TARGETS controlnet control_net_ingest gsb_controlnet
  RUNTIME DESTINATION bin
)
