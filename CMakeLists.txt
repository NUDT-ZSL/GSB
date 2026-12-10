cmake_minimum_required(VERSION 3.16)

# The execution image can expose a wrapper compiler earlier in PATH. Prefer the
# system compiler unless the caller explicitly selected one.
if(NOT DEFINED CMAKE_CXX_COMPILER AND EXISTS "/usr/bin/c++")
  set(CMAKE_CXX_COMPILER "/usr/bin/c++" CACHE FILEPATH "C++ compiler")
endif()

project(wxarchive LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_compile_options(-Wall -Wextra -Wpedantic)

add_library(wxarchive_core STATIC
  src/archive.cpp
  src/frame.cpp
  src/json.cpp
  src/metar.cpp
  src/types.cpp
)
target_include_directories(wxarchive_core
  PUBLIC include
  PRIVATE src
)

if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang" AND
   CMAKE_BUILD_TYPE STREQUAL "Release")
  target_compile_options(wxarchive_core PRIVATE -O3)
endif()

add_executable(wxarchive tools/cli_main.cpp)
target_link_libraries(wxarchive PRIVATE wxarchive_core)
target_include_directories(wxarchive PRIVATE src)

enable_testing()

if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_core.cpp")
  add_executable(wxarchive_tests tests/test_core.cpp)
  target_link_libraries(wxarchive_tests PRIVATE wxarchive_core)
  target_include_directories(wxarchive_tests PRIVATE src)
  add_test(NAME wxarchive.core COMMAND wxarchive_tests)
endif()

install(TARGETS wxarchive wxarchive_core ARCHIVE DESTINATION lib)
install(DIRECTORY include/ DESTINATION include)
