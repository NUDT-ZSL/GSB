cmake_minimum_required(VERSION 3.20)
project(subtitle_gate LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_library(subtitle_gate_core STATIC
    src/gate.cpp
)
target_include_directories(subtitle_gate_core PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)
target_compile_options(subtitle_gate_core PRIVATE
    -Wall -Wextra -Wpedantic
)

add_executable(subtitle_gate src/main.cpp)
target_link_libraries(subtitle_gate PRIVATE subtitle_gate_core)
target_compile_options(subtitle_gate PRIVATE
    -Wall -Wextra -Wpedantic
)

enable_testing()
add_executable(subtitle_tests tests/test_engine.cpp)
target_link_libraries(subtitle_tests PRIVATE subtitle_gate_core)
target_compile_options(subtitle_tests PRIVATE
    -Wall -Wextra -Wpedantic
)
add_test(NAME unit_tests COMMAND subtitle_tests)
