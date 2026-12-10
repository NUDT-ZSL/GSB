cmake_minimum_required(VERSION 3.16)
project(msmatch_qc LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_compile_options(-Wall -Wextra -Wpedantic)

find_package(Threads REQUIRED)

add_library(msmatch_core STATIC
  src/json.cpp
  src/core.cpp
  src/pipeline.cpp
)
target_include_directories(msmatch_core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
target_link_libraries(msmatch_core PUBLIC Threads::Threads)

add_executable(msmatch src/main.cpp)
target_link_libraries(msmatch PRIVATE msmatch_core)

add_executable(msmatch_tests tests/test_core.cpp)
target_link_libraries(msmatch_tests PRIVATE msmatch_core)

enable_testing()
add_test(NAME core_unit COMMAND msmatch_tests)

option(MSMATCH_ENABLE_SANITIZERS "Build tests with ASan/UBSan" OFF)
if(MSMATCH_ENABLE_SANITIZERS)
  target_compile_options(msmatch_core PRIVATE -fsanitize=address,undefined -fno-omit-frame-pointer)
  target_link_options(msmatch_core PRIVATE -fsanitize=address,undefined)
  target_compile_options(msmatch_tests PRIVATE -fsanitize=address,undefined -fno-omit-frame-pointer)
  target_link_options(msmatch_tests PRIVATE -fsanitize=address,undefined)
endif()
