cmake_minimum_required(VERSION 3.20)

project(gsb_ingest VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(GSB_BUILD_TESTS "Build the conformance tests" ON)

add_library(gsb
    src/parser.cpp
    src/replay.cpp
    src/evidence.cpp
    src/fixture.cpp
    src/benchmark.cpp
)

target_include_directories(gsb PUBLIC include)
target_compile_options(gsb PRIVATE
    -Wall
    -Wextra
    -Wpedantic
    -Wconversion
    -Wshadow
)

add_executable(gsb_cli src/main.cpp)
target_link_libraries(gsb_cli PRIVATE gsb)
set_target_properties(gsb_cli PROPERTIES OUTPUT_NAME gsb)

if(GSB_BUILD_TESTS)
    enable_testing()
    add_executable(gsb_tests tests/test_parser.cpp)
    target_link_libraries(gsb_tests PRIVATE gsb)
    add_test(NAME parser_conformance COMMAND gsb_tests)
    add_test(
        NAME fixture_reproduction
        COMMAND gsb reproduce
            --fixture-dir ${CMAKE_CURRENT_SOURCE_DIR}/artifacts/reproduction/fixture
            --out ${CMAKE_CURRENT_BINARY_DIR}/fixture-runs
            --max-evidence 65536
    )
    add_test(
        NAME bounded_evidence
        COMMAND gsb reproduce
            --fixture-dir ${CMAKE_CURRENT_SOURCE_DIR}/artifacts/reproduction/fixture
            --out ${CMAKE_CURRENT_BINARY_DIR}/fixture-runs-bounded
            --max-evidence 8
    )
endif()
