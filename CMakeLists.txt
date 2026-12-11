cmake_minimum_required(VERSION 3.16)

if(NOT DEFINED CMAKE_CXX_COMPILER AND NOT "$ENV{CXX}" AND EXISTS "/usr/bin/g++")
  set(CMAKE_CXX_COMPILER "/usr/bin/g++" CACHE FILEPATH "C++ compiler" FORCE)
endif()

project(glacier_reach VERSION 1.0.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

option(GLACIER_SANITIZE "Build with address and undefined-behavior sanitizers" OFF)

add_library(glacier_reach_core
  src/reachability.cpp
)
target_include_directories(glacier_reach_core PUBLIC include)
target_compile_options(glacier_reach_core PRIVATE
  -Wall -Wextra -Wpedantic -Wconversion -Wshadow
  $<$<CONFIG:Release>:-O3>
  $<$<CONFIG:Release>:-DNDEBUG>
)
if(GLACIER_SANITIZE)
  target_compile_options(glacier_reach_core PRIVATE -fsanitize=address,undefined -fno-omit-frame-pointer)
  target_link_options(glacier_reach_core INTERFACE -fsanitize=address,undefined)
endif()

add_executable(reachctl src/main.cpp)
target_link_libraries(reachctl PRIVATE glacier_reach_core)
target_compile_options(reachctl PRIVATE -Wall -Wextra -Wpedantic)

add_executable(glacier_unit_tests tests/unit.cpp)
target_link_libraries(glacier_unit_tests PRIVATE glacier_reach_core)
target_compile_options(glacier_unit_tests PRIVATE -Wall -Wextra -Wpedantic)

enable_testing()
add_test(NAME glacier_unit_tests COMMAND glacier_unit_tests)

install(TARGETS reachctl RUNTIME DESTINATION bin)
