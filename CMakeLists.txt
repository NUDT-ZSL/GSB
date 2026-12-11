cmake_minimum_required(VERSION 3.20)
project(bird_ringing_merge LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    add_compile_options(-Wall -Wextra -Wpedantic -Wno-unused-parameter)
endif()

if(EXISTS "/tmp/gtest-local/usr/lib/x86_64-linux-gnu/cmake/GTest/GTestConfig.cmake"
   AND NOT GTEST_ROOT AND NOT ENV{GTEST_PREFIX})
    list(APPEND CMAKE_PREFIX_PATH "/tmp/gtest-local/usr")
endif()

find_package(Threads REQUIRED)
find_package(GTest REQUIRED)

add_library(brm_core STATIC
    src/xml_text.cpp
    src/json_writer.cpp
    src/stream_merger.cpp
    src/generator.cpp
)
target_include_directories(brm_core PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)
target_link_libraries(brm_core PUBLIC Threads::Threads)

add_executable(brm tools/brm_main.cpp)
target_link_libraries(brm PRIVATE brm_core)

add_executable(brm_tests tests/test_merger.cpp)
target_link_libraries(brm_tests PRIVATE brm_core GTest::gtest GTest::gtest_main Threads::Threads)

enable_testing()
add_test(NAME brm_gtest COMMAND brm_tests)
