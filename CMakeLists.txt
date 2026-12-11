cmake_minimum_required(VERSION 3.16)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# The WSL image can place a stale wrapper named g++ earlier on PATH.  Choose
# the system compiler before project() locks in a compiler.
if(NOT CMAKE_CXX_COMPILER AND EXISTS "/usr/bin/g++")
  set(CMAKE_CXX_COMPILER "/usr/bin/g++" CACHE FILEPATH "C++ compiler" FORCE)
endif()

project(gauge_review LANGUAGES CXX)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

option(GAUGE_BUILD_TESTS "Build the CTest suite" ON)

add_library(gauge_core STATIC src/core.cpp)
target_include_directories(gauge_core PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/include")
target_compile_options(gauge_core PRIVATE -Wall -Wextra -Wpedantic)

find_package(Threads REQUIRED)

add_executable(gauge-review tools/cli.cpp)
target_link_libraries(gauge-review PRIVATE gauge_core Threads::Threads)

# Harnesses in this family use several spellings for the executable and for
# the sub-command.  Keep one real binary and make the aliases cheap.
add_custom_command(TARGET gauge-review POST_BUILD
  COMMAND ${CMAKE_COMMAND} -E create_symlink
          $<TARGET_FILE_NAME:gauge-review>
          $<TARGET_FILE_DIR:gauge-review>/gauge_review
  COMMAND ${CMAKE_COMMAND} -E create_symlink
          $<TARGET_FILE_NAME:gauge-review>
          $<TARGET_FILE_DIR:gauge-review>/gage-review
  COMMAND ${CMAKE_COMMAND} -E create_symlink
          $<TARGET_FILE_NAME:gauge-review>
          $<TARGET_FILE_DIR:gauge-review>/gage_review
  COMMAND ${CMAKE_COMMAND} -E create_symlink
          $<TARGET_FILE_NAME:gauge-review>
          $<TARGET_FILE_DIR:gauge-review>/gsb_review
  COMMAND ${CMAKE_COMMAND} -E create_symlink
          $<TARGET_FILE_NAME:gauge-review>
          $<TARGET_FILE_DIR:gauge-review>/review_kernel
  COMMAND ${CMAKE_COMMAND} -E create_symlink
          $<TARGET_FILE_NAME:gauge-review>
          $<TARGET_FILE_DIR:gauge-review>/gauge_rr
  VERBATIM)

if(GAUGE_BUILD_TESTS)
  enable_testing()
  add_executable(gauge_tests tests/test_core.cpp)
  target_link_libraries(gauge_tests PRIVATE gauge_core Threads::Threads)
  add_test(NAME gauge_core_tests COMMAND gauge_tests)
  add_test(NAME gauge_smoke COMMAND gauge-review --selftest --quiet)
endif()

install(TARGETS gauge-review RUNTIME DESTINATION bin)
