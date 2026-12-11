cmake_minimum_required(VERSION 3.16)

project(gsb_stream LANGUAGES CXX)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

add_library(gsb
  src/audit.cpp
  src/charset.cpp
  src/json.cpp
  src/kernel.cpp
  src/model.cpp
)
target_include_directories(gsb
  PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}/include
  PRIVATE
    ${CMAKE_CURRENT_SOURCE_DIR}/src
)
target_compile_options(gsb PRIVATE -Wall -Wextra -Wpedantic)

add_executable(gsb_stream tools/gsb_stream.cpp)
target_link_libraries(gsb_stream PRIVATE gsb)
target_include_directories(gsb_stream PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/src)
target_compile_options(gsb_stream PRIVATE -Wall -Wextra -Wpedantic)

add_executable(gsb_gen tools/gsb_gen.cpp)
target_compile_options(gsb_gen PRIVATE -Wall -Wextra -Wpedantic)

include(CTest)
if(BUILD_TESTING)
  add_executable(gsb_selftest tests/kernel_selftest.cpp)
  target_link_libraries(gsb_selftest PRIVATE gsb)
  target_compile_options(gsb_selftest PRIVATE -Wall -Wextra -Wpedantic)
  add_test(NAME gsb_selftest COMMAND gsb_selftest)
endif()
