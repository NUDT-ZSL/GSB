cmake_minimum_required(VERSION 3.16)
project(ldf_adjudicator LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

option(LDF_ENABLE_ASAN "Build with AddressSanitizer and UndefinedBehaviorSanitizer" OFF)

find_package(GTest REQUIRED CONFIG)

add_library(ldf_core STATIC
  src/adjudicator.cpp
  src/json_codec.cpp
  src/json_output.cpp
)
target_include_directories(ldf_core PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)
target_compile_options(ldf_core PRIVATE -Wall -Wextra -Wpedantic)

if(LDF_ENABLE_ASAN)
  target_compile_options(ldf_core PUBLIC -fsanitize=address,undefined -fno-omit-frame-pointer)
  target_link_options(ldf_core PUBLIC -fsanitize=address,undefined)
endif()

add_executable(ldf_cli tools/ldf_cli.cpp)
target_link_libraries(ldf_cli PRIVATE ldf_core)
target_compile_options(ldf_cli PRIVATE -Wall -Wextra -Wpedantic)
if(LDF_ENABLE_ASAN)
  target_compile_options(ldf_cli PRIVATE -fsanitize=address,undefined -fno-omit-frame-pointer)
  target_link_options(ldf_cli PRIVATE -fsanitize=address,undefined)
endif()

add_executable(ldf_tests tests/test_adjudicator.cpp)
target_link_libraries(ldf_tests PRIVATE ldf_core GTest::gtest_main)
target_compile_options(ldf_tests PRIVATE -Wall -Wextra -Wpedantic)
if(LDF_ENABLE_ASAN)
  target_compile_options(ldf_tests PRIVATE -fsanitize=address,undefined -fno-omit-frame-pointer)
  target_link_options(ldf_tests PRIVATE -fsanitize=address,undefined)
endif()

enable_testing()
add_test(NAME ldf_unit COMMAND ldf_tests)
