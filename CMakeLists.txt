cmake_minimum_required(VERSION 3.20)

project(embroidery_review
    VERSION 1.0.0
    LANGUAGES CXX)

if(POLICY CMP0144)
    cmake_policy(SET CMP0144 NEW)
endif()

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_compile_options(-Wall -Wextra -Wno-unused-parameter)
if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU" OR CMAKE_CXX_COMPILER_ID STREQUAL "Clang")
    add_compile_options(-Wno-pedantic)
endif()

include(CheckIPOSupported)
check_ipo_supported(RESULT ipo_supported OUTPUT ipo_error)
if(ipo_supported)
    set(CMAKE_INTERPROCEDURAL_OPTIMIZATION_RELEASE TRUE)
endif()

add_library(embroidery_core STATIC
    src/util.cpp
    src/config.cpp
    src/analyzer.cpp
    src/report.cpp
)
target_include_directories(embroidery_core PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)
target_compile_features(embroidery_core PUBLIC cxx_std_17)

add_executable(embroidery_review tools/cli_main.cpp)
target_link_libraries(embroidery_review PRIVATE embroidery_core)

set(gtest_root_candidates "")
if(DEFINED GTEST_ROOT AND NOT GTEST_ROOT STREQUAL "")
    list(APPEND gtest_root_candidates "${GTEST_ROOT}")
endif()
if(ENV{GTEST_ROOT})
    list(APPEND gtest_root_candidates "$ENV{GTEST_ROOT}")
endif()
list(APPEND gtest_root_candidates
    "$ENV{HOME}/.local/gtest-1.17"
    "/home/liang/.local/gtest-1.17"
    "/usr")

find_package(GTest QUIET CONFIG HINTS ${gtest_root_candidates})
if(GTest_FOUND)
    add_executable(embroidery_tests tests/test_core.cpp)
    target_link_libraries(embroidery_tests PRIVATE embroidery_core GTest::gtest_main)
else()
    find_library(GTEST_LIBRARY
        NAMES gtest libgtest.a
        PATHS
            "$ENV{HOME}/.local/gtest-1.17/lib/x86_64-linux-gnu"
            "/home/liang/.local/gtest-1.17/lib/x86_64-linux-gnu"
            "/usr/lib/x86_64-linux-gnu"
            "/usr/lib"
        NO_DEFAULT_PATH)
    find_library(GTEST_MAIN_LIBRARY
        NAMES gtest_main libgtest_main.a
        PATHS
            "$ENV{HOME}/.local/gtest-1.17/lib/x86_64-linux-gnu"
            "/home/liang/.local/gtest-1.17/lib/x86_64-linux-gnu"
            "/usr/lib/x86_64-linux-gnu"
            "/usr/lib"
        NO_DEFAULT_PATH)
    find_path(GTEST_INCLUDE_DIR
        NAMES gtest/gtest.h
        PATHS
            "$ENV{HOME}/.local/gtest-1.17/include"
            "/home/liang/.local/gtest-1.17/include"
            "/usr/include"
        NO_DEFAULT_PATH)
    if(NOT GTEST_LIBRARY OR NOT GTEST_MAIN_LIBRARY OR NOT GTEST_INCLUDE_DIR)
        message(FATAL_ERROR "GoogleTest was not found. Install gtest or set GTEST_ROOT.")
    endif()
    add_executable(embroidery_tests tests/test_core.cpp)
    target_include_directories(embroidery_tests PRIVATE ${GTEST_INCLUDE_DIR})
    target_link_libraries(embroidery_tests PRIVATE embroidery_core ${GTEST_MAIN_LIBRARY} ${GTEST_LIBRARY} pthread)
endif()

enable_testing()
add_test(NAME embroidery_unit_tests COMMAND embroidery_tests)
