cmake_minimum_required(VERSION 3.16)
project(radio_band_diag LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

add_compile_options(-Wall -Wextra -Wpedantic)

add_library(rbd_diag STATIC
  src/record.cpp
  src/ingest.cpp
  src/kernel.cpp
  src/diagnostics.cpp
  src/drift.cpp
  src/evidence.cpp
)
target_include_directories(rbd_diag PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/src)

add_executable(rbd_diag_cli tools/main.cpp)
target_link_libraries(rbd_diag_cli PRIVATE rbd_diag)
set_target_properties(rbd_diag_cli PROPERTIES OUTPUT_NAME rbd_diag)

option(RBD_BUILD_TESTS "Build unit tests" ON)
if(RBD_BUILD_TESTS)
  enable_testing()
  # GoogleTest: prefer an installed/system package, then a local source tree,
  # then FetchContent from the network. No other third-party dependency exists.
  find_package(GTest QUIET)
  if(NOT GTest_FOUND)
    set(_gtest_local "$ENV{RBD_GTEST_DIR}")
    if(NOT _gtest_local AND EXISTS "/tmp/gtest-root/usr/src/googletest/CMakeLists.txt")
      set(_gtest_local "/tmp/gtest-root/usr/src/googletest")
    endif()
    if(_gtest_local)
      message(STATUS "Using local GoogleTest source: ${_gtest_local}")
      set(INSTALL_GTEST OFF CACHE BOOL "" FORCE)
      add_subdirectory(${_gtest_local} ${CMAKE_BINARY_DIR}/gtest-build EXCLUDE_FROM_ALL)
    else()
      include(FetchContent)
      FetchContent_Declare(googletest
        GIT_REPOSITORY https://github.com/google/googletest.git
        GIT_TAG v1.14.0)
      set(INSTALL_GTEST OFF CACHE BOOL "" FORCE)
      FetchContent_MakeAvailable(googletest)
    endif()
  endif()

  add_executable(rbd_diag_tests
    tests/test_ratio.cpp
    tests/test_scaling.cpp
    tests/test_oob.cpp
    tests/test_drift.cpp
    tests/test_ingest.cpp
    tests/test_evidence_verdict.cpp
    tests/test_scale_perf.cpp
    tests/reference.cpp
  )
  target_link_libraries(rbd_diag_tests PRIVATE rbd_diag GTest::gtest GTest::gtest_main)
  include(GoogleTest)
  add_test(NAME rbd_diag_tests COMMAND rbd_diag_tests)
endif()
