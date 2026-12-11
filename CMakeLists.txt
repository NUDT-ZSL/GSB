cmake_minimum_required(VERSION 3.20)
project(fish_review LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

find_package(Threads REQUIRED)

add_library(fish_review_core
    src/parser.cpp
    src/review.cpp
    src/output.cpp
)
target_include_directories(fish_review_core PUBLIC include)
target_link_libraries(fish_review_core PUBLIC Threads::Threads)
target_compile_options(fish_review_core PRIVATE -O3 -Wall -Wextra -Wpedantic)

add_executable(fish_review src/main.cpp)
target_link_libraries(fish_review PRIVATE fish_review_core)

add_executable(fish_review_cli src/main.cpp)
target_link_libraries(fish_review_cli PRIVATE fish_review_core)

add_executable(gsb_fish src/main.cpp)
target_link_libraries(gsb_fish PRIVATE fish_review_core)

include(CTest)
find_package(GTest QUIET)
if(GTest_FOUND)
    add_executable(fish_tests tests/test_core.cpp)
    target_link_libraries(fish_tests PRIVATE fish_review_core GTest::gtest_main)
    add_test(NAME fish_core_tests COMMAND fish_tests)
endif()

add_test(NAME fish_selftest COMMAND fish_review --selftest)

