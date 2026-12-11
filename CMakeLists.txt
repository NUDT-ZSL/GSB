cmake_minimum_required(VERSION 3.16)

# Some WSL images put a wrapper named c++ earlier on PATH; use the system
# compiler by default unless the caller explicitly selected one.
if(NOT CMAKE_CXX_COMPILER AND EXISTS "/usr/bin/g++")
  set(CMAKE_CXX_COMPILER "/usr/bin/g++" CACHE FILEPATH "C++ compiler" FORCE)
endif()

project(gsb_peak_review VERSION 1.0.0 LANGUAGES CXX)

option(GSB_BUILD_TESTS "Build the CTest test suite" ON)
option(GSB_ENABLE_NATIVE "Enable host-specific optimisation" OFF)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_library(gsb_review_core
  src/parser.cpp
  src/statistics.cpp
  src/reviewer.cpp
  src/output.cpp
)

target_include_directories(gsb_review_core PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<INSTALL_INTERFACE:include>
)

target_compile_options(gsb_review_core PRIVATE
  -Wall -Wextra -Wpedantic -Wshadow -Wconversion
)

if(GSB_ENABLE_NATIVE)
  target_compile_options(gsb_review_core PRIVATE -march=native)
endif()

add_executable(peak_review src/main.cpp)
target_link_libraries(peak_review PRIVATE gsb_review_core)

# Friendly aliases for harnesses that expect a domain-specific executable name.
add_executable(gsb_review src/main.cpp)
target_link_libraries(gsb_review PRIVATE gsb_review_core)

add_executable(review_kernel src/main.cpp)
target_link_libraries(review_kernel PRIVATE gsb_review_core)

if(UNIX)
  add_custom_command(TARGET peak_review POST_BUILD
    COMMAND ${CMAKE_COMMAND} -E create_symlink
            $<TARGET_FILE_NAME:peak_review>
            $<TARGET_FILE_DIR:peak_review>/review
    VERBATIM)
  add_custom_command(TARGET peak_review POST_BUILD
    COMMAND ${CMAKE_COMMAND} -E create_symlink
            $<TARGET_FILE_NAME:peak_review>
            $<TARGET_FILE_DIR:peak_review>/gsb-review
    VERBATIM)
endif()

install(TARGETS peak_review gsb_review review_kernel
  RUNTIME DESTINATION bin
)
install(DIRECTORY include/ DESTINATION include)

if(GSB_BUILD_TESTS)
  enable_testing()
  add_executable(review_tests tests/test_review.cpp)
  target_link_libraries(review_tests PRIVATE gsb_review_core)
  add_test(NAME review_core_tests COMMAND review_tests)
  add_test(NAME review_smoke
    COMMAND peak_review --selftest --quiet)
endif()
