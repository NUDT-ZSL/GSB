cmake_minimum_required(VERSION 3.20)
project(facility_kernel LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_compile_options(-Wall -Wextra -Wpedantic)
if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU" OR CMAKE_CXX_COMPILER_ID STREQUAL "Clang")
  add_compile_options(-O3 -DNDEBUG -fno-omit-frame-pointer)
endif()

find_package(Threads REQUIRED)

add_library(facility_kernel SHARED
  src/facility_kernel.cpp
)
target_include_directories(facility_kernel PUBLIC
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)
set_target_properties(facility_kernel PROPERTIES
  POSITION_INDEPENDENT_CODE ON
  C_VISIBILITY_PRESET hidden
  CXX_VISIBILITY_PRESET hidden
  BUILD_RPATH "$ORIGIN"
  INSTALL_RPATH "$ORIGIN"
)
target_link_libraries(facility_kernel PUBLIC Threads::Threads)

add_executable(fk-generate
  src/generator.cpp
)
target_include_directories(fk-generate PRIVATE
  ${CMAKE_CURRENT_SOURCE_DIR}/src
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)

add_executable(fk-replay
  src/replay.cpp
)
target_include_directories(fk-replay PRIVATE
  ${CMAKE_CURRENT_SOURCE_DIR}/src
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)
target_link_libraries(fk-replay PRIVATE facility_kernel Threads::Threads)
set_target_properties(fk-replay PROPERTIES
  BUILD_RPATH "$ORIGIN"
  INSTALL_RPATH "$ORIGIN"
)

add_executable(fk-thread-stress
  tools/thread_stress.cpp
)
target_include_directories(fk-thread-stress PRIVATE
  ${CMAKE_CURRENT_SOURCE_DIR}/include
)
target_link_libraries(fk-thread-stress PRIVATE facility_kernel Threads::Threads)
set_target_properties(fk-thread-stress PROPERTIES
  BUILD_RPATH "$ORIGIN"
  INSTALL_RPATH "$ORIGIN"
)

enable_testing()
add_executable(fk_tests
  tests/test_kernel.cpp
)
target_link_libraries(fk_tests PRIVATE facility_kernel Threads::Threads)
set_target_properties(fk_tests PROPERTIES
  BUILD_RPATH "$ORIGIN"
  INSTALL_RPATH "$ORIGIN"
)
add_test(NAME kernel_unit COMMAND fk_tests)

install(TARGETS facility_kernel fk-generate fk-replay fk-thread-stress
  LIBRARY DESTINATION lib
  RUNTIME DESTINATION bin
)
install(FILES include/facility_kernel/facility_kernel.h DESTINATION include/facility_kernel)
