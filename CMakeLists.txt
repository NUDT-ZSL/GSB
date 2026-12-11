cmake_minimum_required(VERSION 3.16)

project(sectorledger LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_library(sectorledger_core STATIC
  src/core.cpp
  src/jsonl.cpp
  src/output.cpp
)

target_include_directories(sectorledger_core PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)

target_compile_options(sectorledger_core PRIVATE
  -O2
  -Wall
  -Wextra
  -Wpedantic
  -Wshadow
)

find_package(Threads REQUIRED)
target_link_libraries(sectorledger_core PUBLIC Threads::Threads)

add_executable(sectorledger src/cli.cpp)
target_link_libraries(sectorledger PRIVATE sectorledger_core)
target_compile_options(sectorledger PRIVATE
  -O2
  -Wall
  -Wextra
  -Wpedantic
  -Wshadow
)

enable_testing()

add_compile_definitions(SECTORLEDGER_SOURCE_DIR="${CMAKE_SOURCE_DIR}")

add_executable(sectorledger_unit tests/test_core.cpp)
target_link_libraries(sectorledger_unit PRIVATE sectorledger_core)
target_compile_definitions(sectorledger_unit PRIVATE
  SECTORLEDGER_SOURCE_DIR="${CMAKE_SOURCE_DIR}"
)
target_compile_options(sectorledger_unit PRIVATE
  -Wall
  -Wextra
  -Wpedantic
)
add_test(NAME sectorledger_unit COMMAND sectorledger_unit)

set(SECTORLEDGER_GTEST_PREFIX
  "$ENV{GTEST_ROOT}"
  "/home/liang/.local/gtest-1.17"
  "/usr"
  "/usr/local"
)

find_package(GTest CONFIG QUIET
  HINTS
    /home/liang/.local/gtest-1.17/lib/x86_64-linux-gnu/cmake/GTest
    /usr/lib/x86_64-linux-gnu/cmake/GTest
    /usr/local/lib/cmake/GTest
)

if(GTest_FOUND)
  add_executable(sectorledger_gtest tests/test_gtest.cpp)
  target_link_libraries(sectorledger_gtest PRIVATE sectorledger_core GTest::gtest_main)
  target_compile_definitions(sectorledger_gtest PRIVATE
    SECTORLEDGER_SOURCE_DIR="${CMAKE_SOURCE_DIR}"
  )
  add_test(NAME sectorledger_gtest COMMAND sectorledger_gtest)
else()
  find_path(SECTORLEDGER_GTEST_INCLUDE_DIR gtest/gtest.h
    HINTS ${SECTORLEDGER_GTEST_PREFIX}
    PATH_SUFFIXES include
  )
  find_library(SECTORLEDGER_GTEST_LIBRARY NAMES gtest libgtest
    HINTS ${SECTORLEDGER_GTEST_PREFIX}
    PATH_SUFFIXES lib lib/x86_64-linux-gnu
  )
  find_library(SECTORLEDGER_GTEST_MAIN_LIBRARY NAMES gtest_main libgtest_main
    HINTS ${SECTORLEDGER_GTEST_PREFIX}
    PATH_SUFFIXES lib lib/x86_64-linux-gnu
  )

  if(SECTORLEDGER_GTEST_INCLUDE_DIR AND SECTORLEDGER_GTEST_LIBRARY AND SECTORLEDGER_GTEST_MAIN_LIBRARY)
    add_executable(sectorledger_gtest tests/test_gtest.cpp)
    target_include_directories(sectorledger_gtest PRIVATE ${SECTORLEDGER_GTEST_INCLUDE_DIR})
    target_compile_definitions(sectorledger_gtest PRIVATE
      SECTORLEDGER_SOURCE_DIR="${CMAKE_SOURCE_DIR}"
    )
    target_link_libraries(sectorledger_gtest PRIVATE
      sectorledger_core
      ${SECTORLEDGER_GTEST_MAIN_LIBRARY}
      ${SECTORLEDGER_GTEST_LIBRARY}
      Threads::Threads
    )
    add_test(NAME sectorledger_gtest COMMAND sectorledger_gtest)
  else()
    message(STATUS "GoogleTest not found; standalone sectorledger_unit still covers the contract.")
  endif()
endif()
