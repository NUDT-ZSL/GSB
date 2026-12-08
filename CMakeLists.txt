cmake_minimum_required(VERSION 3.16)

project(gsb_weave_kernel LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_library(gsb_core STATIC
    src/gsb/FrameCodec.cpp
    src/gsb/Decoder.cpp
    src/gsb/Compare.cpp
    src/gsb/Generator.cpp
    src/gsb/SelfTest.cpp
)

target_include_directories(gsb_core PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
)

if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(gsb_core PRIVATE -Wall -Wextra -Wpedantic -Wno-unused-parameter)
endif()

add_executable(gsb_tool src/app/main.cpp)
target_link_libraries(gsb_tool PRIVATE gsb_core)

add_executable(gsb_example examples/example.cpp)
target_link_libraries(gsb_example PRIVATE gsb_core)

if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(gsb_tool PRIVATE -Wall -Wextra -Wpedantic -Wno-unused-parameter)
    target_compile_options(gsb_example PRIVATE -Wall -Wextra -Wpedantic -Wno-unused-parameter)
endif()

enable_testing()
add_test(NAME gsb_selftest COMMAND gsb_tool selftest)

add_custom_target(run-example
    COMMAND gsb_example --out ${CMAKE_CURRENT_SOURCE_DIR}/work/example
    WORKING_DIRECTORY ${CMAKE_CURRENT_SOURCE_DIR}
    COMMENT "Run deterministic GSB example"
    VERBATIM
)
