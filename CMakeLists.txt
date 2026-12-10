cmake_minimum_required(VERSION 3.20)

project(gsb_cosmic_compensation LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(GSB_BUILD_TESTS "Build GoogleTest tests" ON)
option(GSB_STRICT_WARNINGS "Enable strict compiler warnings" ON)

add_library(gsb_compensation
    src/compensation.cpp
)
target_include_directories(gsb_compensation PUBLIC include)
target_compile_options(gsb_compensation PRIVATE
    $<$<CXX_COMPILER_ID:GNU,Clang>:-Wall;-Wextra;-Wpedantic;-Wconversion;-Wshadow>
)

add_executable(gsb_compensate src/main.cpp)
target_link_libraries(gsb_compensate PRIVATE gsb_compensation)

add_executable(gsb_sequential_baseline src/sequential_baseline.cpp)
target_link_libraries(gsb_sequential_baseline PRIVATE gsb_compensation)

add_executable(gsb_generate_fixtures tools/generate_fixtures.cpp)
target_link_libraries(gsb_generate_fixtures PRIVATE gsb_compensation)

if(GSB_BUILD_TESTS)
    include(CTest)
    enable_testing()

    find_package(GTest QUIET)
    if(NOT TARGET GTest::gtest)
        add_subdirectory(third_party/googletest EXCLUDE_FROM_ALL)
    endif()

    add_executable(gsb_tests tests/compensation_test.cpp)
    target_link_libraries(gsb_tests PRIVATE gsb_compensation GTest::gtest_main)
    target_compile_definitions(gsb_tests PRIVATE
        GSB_SOURCE_DIR="${CMAKE_SOURCE_DIR}"
    )
    include(GoogleTest)
    gtest_discover_tests(gsb_tests)
endif()
