cmake_minimum_required(VERSION 3.16)
project(endgame_kernel LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

add_compile_options(-Wall -Wextra -Wpedantic)

add_library(egk STATIC
  src/base.cpp
  src/flatmap.cpp
  src/binary.cpp
  src/parser.cpp
  src/evaluator.cpp
  src/cache.cpp
  src/sink.cpp
)
target_include_directories(egk PUBLIC include)

add_executable(endgame src/main.cpp)
target_link_libraries(endgame PRIVATE egk)

add_executable(egk_tests tests/unit.cpp)
target_link_libraries(egk_tests PRIVATE egk)

enable_testing()
add_test(NAME unit COMMAND egk_tests)
