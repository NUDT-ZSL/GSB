cmake_minimum_required(VERSION 3.16)

if(NOT DEFINED CMAKE_CXX_COMPILER OR CMAKE_CXX_COMPILER STREQUAL "")
    foreach(_gsb_candidate /usr/bin/g++ /usr/local/bin/g++ g++)
        if(_gsb_candidate STREQUAL "g++")
            break()
        endif()
        if(EXISTS "${_gsb_candidate}")
            set(CMAKE_CXX_COMPILER "${_gsb_candidate}" CACHE FILEPATH "C++ compiler" FORCE)
            break()
        endif()
    endforeach()
endif()

project(gsb_gauge_adjudication LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_compile_options(-Wall -Wextra -Wpedantic -Wno-unused-parameter)

set(GSB_CORE_SOURCES
    src/jsonmini.hpp
    src/data.hpp
    src/stats.hpp
    src/stats.cpp
    src/loader.cpp
    src/generator.cpp
    src/reference.cpp
    src/adjudicator.cpp
    src/report.cpp
)

add_library(gsbcore STATIC ${GSB_CORE_SOURCES})
target_include_directories(gsbcore PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/src")
target_compile_definitions(gsbcore PUBLIC GSB_VERSION="1.0.0")

add_executable(gsb_adjudicate src/cli_adjudicate.cpp)
target_link_libraries(gsb_adjudicate PRIVATE gsbcore)

add_executable(gsb_gen src/cli_gen.cpp)
target_link_libraries(gsb_gen PRIVATE gsbcore)

add_executable(gsb_tests src/cli_tests.cpp)
target_link_libraries(gsb_tests PRIVATE gsbcore)

add_executable(gsb_accept src/cli_accept.cpp)
target_link_libraries(gsb_accept PRIVATE gsbcore)

enable_testing()

add_test(NAME unit_tests COMMAND gsb_tests)
set_tests_properties(unit_tests PROPERTIES WORKING_DIRECTORY "${CMAKE_BINARY_DIR}")

add_test(
    NAME acceptance_gates
    COMMAND gsb_accept --workdir "${CMAKE_BINARY_DIR}/accept-work" --out "${CMAKE_BINARY_DIR}/acceptance_report.json"
    WORKING_DIRECTORY "${CMAKE_BINARY_DIR}"
)
set_tests_properties(acceptance_gates PROPERTIES TIMEOUT 300)
