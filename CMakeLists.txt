cmake_minimum_required(VERSION 3.20)

project(ocean_glider_attribution LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_compile_options(-Wall -Wextra -Wpedantic -Wshadow)

if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  set(CMAKE_CXX_FLAGS_RELEASE "-O3 -DNDEBUG" CACHE STRING "" FORCE)
endif()

set(CMAKE_INTERPROCEDURAL_OPTIMIZATION_RELEASE ON)

option(OCEAN_ENABLE_SANITIZERS "Build tests with AddressSanitizer and UndefinedBehaviorSanitizer" OFF)
if(OCEAN_ENABLE_SANITIZERS)
  add_compile_options(-fsanitize=address,undefined -fno-omit-frame-pointer)
  add_link_options(-fsanitize=address,undefined)
endif()

add_library(ocean_attribution
  src/attribution.cpp
  src/reference.cpp
  src/checks.cpp
  src/benchmark.cpp
  src/dataset_gen.cpp
  src/json_util.cpp
)
target_include_directories(ocean_attribution PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)

add_executable(ocean_cli src/cli.cpp)
target_link_libraries(ocean_cli PRIVATE ocean_attribution)

add_executable(ocean_example examples/stream_example.cpp)
target_link_libraries(ocean_example PRIVATE ocean_attribution)

add_executable(ocean_tests tests/test_kernel.cpp)
target_link_libraries(ocean_tests PRIVATE ocean_attribution)

enable_testing()
add_test(NAME ocean_kernel_tests COMMAND ocean_tests)
