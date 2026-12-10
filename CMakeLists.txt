cmake_minimum_required(VERSION 3.20)
project(celllab_diagnostic_kernel LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_library(celllab_core STATIC
  src/celllab_core.cpp
  src/generator.cpp
)
target_include_directories(celllab_core PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)
target_compile_options(celllab_core PRIVATE
  -Wall -Wextra -Wpedantic -Wno-unused-parameter
)

foreach(app diagnose query generate baseline)
  add_executable(celllab_${app} apps/${app}.cpp)
  target_link_libraries(celllab_${app} PRIVATE celllab_core)
  target_compile_options(celllab_${app} PRIVATE
    -Wall -Wextra -Wpedantic -Wno-unused-parameter
  )
endforeach()

add_executable(celllab_tests tests/test_core.cpp)
target_link_libraries(celllab_tests PRIVATE celllab_core)
target_compile_options(celllab_tests PRIVATE
  -Wall -Wextra -Wpedantic -Wno-unused-parameter
)

enable_testing()
add_test(NAME core_invariants COMMAND celllab_tests)
