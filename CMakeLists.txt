cmake_minimum_required(VERSION 3.16)

if(NOT CMAKE_CXX_COMPILER AND EXISTS "/usr/bin/g++")
  set(CMAKE_CXX_COMPILER "/usr/bin/g++" CACHE FILEPATH "C++ compiler" FORCE)
endif()

project(phytoplankton_diagnosis VERSION 1.0.0 LANGUAGES CXX)
find_package(Threads REQUIRED)

option(GSB_BUILD_TESTS "Build the CTest test suite" ON)
option(GSB_ENABLE_NATIVE "Enable host-specific optimisation" OFF)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_library(phyto_core
  src/parser.cpp
  src/diagnosis.cpp
  src/output.cpp
)
target_link_libraries(phyto_core PUBLIC Threads::Threads)

target_include_directories(phyto_core PUBLIC
  $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
  $<INSTALL_INTERFACE:include>
)

target_compile_options(phyto_core PRIVATE
  -Wall -Wextra -Wpedantic -Wshadow -Wconversion
)

if(GSB_ENABLE_NATIVE)
  target_compile_options(phyto_core PRIVATE -march=native)
endif()

add_executable(phyto_diagnose src/main.cpp)
target_link_libraries(phyto_diagnose PRIVATE phyto_core)

add_executable(gsb_diagnose src/main.cpp)
target_link_libraries(gsb_diagnose PRIVATE phyto_core)

add_executable(diagnose src/main.cpp)
target_link_libraries(diagnose PRIVATE phyto_core)

if(UNIX)
  add_custom_command(TARGET phyto_diagnose POST_BUILD
    COMMAND ${CMAKE_COMMAND} -E create_symlink
            $<TARGET_FILE_NAME:phyto_diagnose>
            $<TARGET_FILE_DIR:phyto_diagnose>/phyto
    VERBATIM)
endif()

install(TARGETS phyto_diagnose gsb_diagnose diagnose
  RUNTIME DESTINATION bin
)
install(DIRECTORY include/ DESTINATION include)

if(GSB_BUILD_TESTS)
  enable_testing()
  add_executable(phyto_tests tests/test_core.cpp)
  target_link_libraries(phyto_tests PRIVATE phyto_core)
  add_test(NAME phyto_core_tests COMMAND phyto_tests)
  add_test(NAME phyto_smoke COMMAND phyto_diagnose --selftest --quiet)
endif()
