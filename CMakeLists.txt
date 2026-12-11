cmake_minimum_required(VERSION 3.16)

# Some managed Ubuntu images inject a stale CXX wrapper through the
# environment. Prefer the distribution compiler when it is available.
if(NOT DEFINED CMAKE_CXX_COMPILER AND EXISTS "/usr/bin/g++")
    set(CMAKE_CXX_COMPILER "/usr/bin/g++")
endif()

project(gsb_spectrum_ledger LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_executable(gsb src/gsb.cpp)
target_compile_options(gsb PRIVATE
    -O3
    -DNDEBUG
    -Wall
    -Wextra
    -Wconversion
    -Wshadow)

enable_testing()
find_package(Python3 COMPONENTS Interpreter)
if(Python3_Interpreter_FOUND)
    add_test(NAME gsb_selftest COMMAND gsb selftest)
    add_test(NAME gsb_integration
        COMMAND ${Python3_EXECUTABLE}
                ${CMAKE_CURRENT_SOURCE_DIR}/tests/test_gsb.py
                $<TARGET_FILE:gsb>)
endif()
