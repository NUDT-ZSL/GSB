cmake_minimum_required(VERSION 3.20)

project(aerowx_gateway VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(AEROWX_BUILD_TESTS "Build the test executable" ON)
set(CMAKE_INTERPROCEDURAL_OPTIMIZATION_RELEASE ON)

add_library(aerowx_core
    src/base64.cpp
    src/gateway.cpp
    src/generator.cpp
    src/json.cpp
    src/metrics.cpp
    src/output.cpp
    src/reference.cpp
    src/runner.cpp
)

target_include_directories(aerowx_core PUBLIC include)
target_compile_options(aerowx_core PRIVATE
    -Wall -Wextra -Wpedantic -Wconversion -Wshadow
    -O3 -fno-exceptions
)
target_link_libraries(aerowx_core PUBLIC pthread)

add_executable(aerowx-gateway src/main.cpp)
target_link_libraries(aerowx-gateway PRIVATE aerowx_core)
target_compile_options(aerowx-gateway PRIVATE -Wall -Wextra -Wpedantic -O3)

if(AEROWX_BUILD_TESTS)
    enable_testing()
    add_executable(aerowx-tests tests/test_main.cpp)
    target_link_libraries(aerowx-tests PRIVATE aerowx_core)
    target_compile_options(aerowx-tests PRIVATE -Wall -Wextra -Wpedantic -O2)
    add_test(NAME aerowx-tests COMMAND aerowx-tests)
endif()
