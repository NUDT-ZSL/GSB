cmake_minimum_required(VERSION 3.16)

# Some developer shells put a stale compiler wrapper ahead of /usr/bin.
# Prefer a known-good absolute compiler when the caller did not choose one.
if(NOT CMAKE_CXX_COMPILER AND NOT DEFINED ENV{CXX})
    foreach(candidate /usr/bin/g++ /usr/bin/g++-15 /usr/bin/clang++)
        if(EXISTS "${candidate}")
            execute_process(
                COMMAND "${candidate}" --version
                RESULT_VARIABLE candidate_status
                OUTPUT_QUIET
                ERROR_QUIET
            )
            if(candidate_status EQUAL 0)
                set(CMAKE_CXX_COMPILER "${candidate}" CACHE FILEPATH
                    "C++ compiler selected from a known-good system path")
                break()
            endif()
        endif()
    endforeach()
endif()

project(gsb_reducer VERSION 1.0.0 LANGUAGES CXX)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(GSB_ENABLE_SANITIZERS "Build with address and undefined behavior sanitizers" OFF)

add_library(gsb_core STATIC
    src/format.cpp
    src/reducer.cpp
    src/generator.cpp
    src/json.cpp
)

target_include_directories(gsb_core PUBLIC include)
target_compile_options(gsb_core PRIVATE
    -Wall -Wextra -Wpedantic -Wconversion -Wshadow
)

if(GSB_ENABLE_SANITIZERS)
    target_compile_options(gsb_core PUBLIC -fsanitize=address,undefined -fno-omit-frame-pointer)
    target_link_options(gsb_core PUBLIC -fsanitize=address,undefined)
endif()

add_executable(gsb_reducer src/main.cpp)
target_link_libraries(gsb_reducer PRIVATE gsb_core)

add_executable(gsb_generate src/generate_main.cpp)
target_link_libraries(gsb_generate PRIVATE gsb_core)

add_executable(gsb_selfcheck tests/selfcheck.cpp)
target_link_libraries(gsb_selfcheck PRIVATE gsb_core)

enable_testing()

add_test(NAME gsb_selfcheck_quick COMMAND gsb_selfcheck --quick)
set_tests_properties(gsb_selfcheck_quick PROPERTIES TIMEOUT 120)
