cmake_minimum_required(VERSION 3.20)

if(NOT DEFINED CMAKE_CXX_COMPILER AND EXISTS "/usr/bin/g++-15")
    set(CMAKE_CXX_COMPILER "/usr/bin/g++-15" CACHE FILEPATH
        "C++ compiler selected for the local WSL toolchain")
endif()

project(inkernel VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(INKERNEL_BUILD_TESTS "Build the self-contained test executable" ON)

add_library(inkernel_core
    src/json.cpp
    src/kernel.cpp
    src/report.cpp
)

target_include_directories(inkernel_core PUBLIC include)

target_compile_options(inkernel_core PRIVATE
    -Wall
    -Wextra
    -Wpedantic
)

add_executable(inkernel src/main.cpp)
target_link_libraries(inkernel PRIVATE inkernel_core)

if(INKERNEL_BUILD_TESTS)
    enable_testing()
    add_executable(inkernel_tests tests/test_core.cpp)
    target_link_libraries(inkernel_tests PRIVATE inkernel_core)
    add_test(NAME inkernel_core COMMAND inkernel_tests)
endif()

install(TARGETS inkernel RUNTIME DESTINATION bin)
