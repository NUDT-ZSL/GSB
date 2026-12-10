cmake_minimum_required(VERSION 3.16)

# Some WSL images put a wrapper named g++ earlier on PATH than the real
# toolchain.  Prefer the system compiler when it is available and the caller
# did not explicitly choose one.
if(NOT DEFINED CMAKE_CXX_COMPILER AND EXISTS "/usr/bin/g++")
  execute_process(
    COMMAND /usr/bin/g++ --version
    RESULT_VARIABLE AD_GXX_CHECK
    OUTPUT_QUIET
    ERROR_QUIET)
  if(AD_GXX_CHECK EQUAL 0)
    set(CMAKE_CXX_COMPILER "/usr/bin/g++" CACHE FILEPATH "C++ compiler" FORCE)
  endif()
endif()

project(archaeodensity LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

add_library(archaeodensity_core
  src/json.cpp
  src/core.cpp
  src/report.cpp
)

target_include_directories(archaeodensity_core PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)

target_compile_options(archaeodensity_core PRIVATE
  -O3 -Wall -Wextra -Wpedantic
)

add_executable(archaeodensity src/main.cpp)
target_link_libraries(archaeodensity PRIVATE archaeodensity_core)

add_executable(archaeodensity_tests tests/test_core.cpp)
target_link_libraries(archaeodensity_tests PRIVATE archaeodensity_core)

enable_testing()
add_test(NAME core COMMAND archaeodensity_tests)

install(TARGETS archaeodensity RUNTIME DESTINATION bin)
