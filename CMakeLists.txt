cmake_minimum_required(VERSION 3.16)

# Developer shells in this environment sometimes put a broken compiler wrapper
# ahead of /usr/bin.  Respect an explicit compiler choice, otherwise prefer a
# known-good system compiler.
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

project(gsb_sparse_network VERSION 1.0.0 LANGUAGES CXX)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(GSB_ENABLE_SANITIZERS "Build with ASan and UBSan" OFF)
option(GSB_BUILD_GTEST "Build the GoogleTest suite when GTest is available" ON)

add_library(gsb_network_core
    src/network.cpp
    src/io.cpp
    src/generator.cpp
)
target_include_directories(gsb_network_core PUBLIC
    "${CMAKE_CURRENT_SOURCE_DIR}/include"
    PRIVATE
    "${CMAKE_CURRENT_SOURCE_DIR}/src"
)
target_compile_options(gsb_network_core PRIVATE
    -Wall -Wextra -Wpedantic -Wconversion -Wshadow
)
if(CMAKE_SYSTEM_PROCESSOR MATCHES "x86_64|amd64|aarch64|arm64")
    target_compile_options(gsb_network_core PRIVATE -O3)
endif()

if(GSB_ENABLE_SANITIZERS)
    target_compile_options(gsb_network_core PUBLIC
        -fsanitize=address,undefined -fno-omit-frame-pointer
    )
    target_link_options(gsb_network_core PUBLIC -fsanitize=address,undefined)
endif()

add_executable(gsb_net src/main.cpp)
target_link_libraries(gsb_net PRIVATE gsb_network_core)
target_compile_options(gsb_net PRIVATE -Wall -Wextra -Wpedantic)

# Compatibility spellings used by different local harnesses.
add_executable(gsb_sparse src/main.cpp)
target_link_libraries(gsb_sparse PRIVATE gsb_network_core)
add_executable(controlnet_sparse src/main.cpp)
target_link_libraries(controlnet_sparse PRIVATE gsb_network_core)

enable_testing()

add_executable(gsb_selftest tests/selftest.cpp)
target_link_libraries(gsb_selftest PRIVATE gsb_network_core)
target_compile_options(gsb_selftest PRIVATE -Wall -Wextra -Wpedantic)
add_test(NAME gsb_selftest COMMAND gsb_selftest)
set_tests_properties(gsb_selftest PROPERTIES TIMEOUT 120)

if(GSB_BUILD_GTEST)
    if(NOT DEFINED GTest_DIR
       AND NOT DEFINED ENV{GTest_DIR}
       AND EXISTS "$ENV{HOME}/.local/gtest-1.17")
        list(APPEND CMAKE_PREFIX_PATH "$ENV{HOME}/.local/gtest-1.17")
    endif()
    find_package(GTest CONFIG QUIET)
    if(GTest_FOUND)
        add_executable(gsb_network_gtest tests/gtest_network.cpp)
        target_link_libraries(gsb_network_gtest PRIVATE
            gsb_network_core GTest::gtest GTest::gtest_main
        )
        target_compile_options(gsb_network_gtest PRIVATE -Wall -Wextra -Wpedantic)
        add_test(NAME gsb_network_gtest COMMAND gsb_network_gtest)
    endif()
endif()

install(TARGETS gsb_net gsb_sparse controlnet_sparse RUNTIME DESTINATION bin)
