cmake_minimum_required(VERSION 3.16)
project(puppet_archive_kernel VERSION 1.0.0 LANGUAGES CXX)

include(GNUInstallDirs)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
    set(CMAKE_BUILD_TYPE Release CACHE STRING "Build type" FORCE)
endif()

add_library(puppet_archive STATIC
    src/puppet_archive.cpp
)
add_library(puppet_archive::puppet_archive ALIAS puppet_archive)
target_include_directories(puppet_archive PUBLIC
    $<BUILD_INTERFACE:${CMAKE_CURRENT_SOURCE_DIR}/include>
    $<INSTALL_INTERFACE:${CMAKE_INSTALL_INCLUDEDIR}>
)
target_compile_options(puppet_archive PRIVATE
    $<$<CXX_COMPILER_ID:GNU,Clang>:-Wall -Wextra -Wno-unused-parameter>
)

add_executable(puppet_cli src/cli.cpp)
target_link_libraries(puppet_cli PRIVATE puppet_archive)
target_compile_options(puppet_cli PRIVATE
    $<$<CXX_COMPILER_ID:GNU,Clang>:-Wall -Wextra -Wno-unused-parameter>
)

add_executable(puppet_tests tests/test_kernel.cpp)
target_link_libraries(puppet_tests PRIVATE puppet_archive)
target_compile_options(puppet_tests PRIVATE
    $<$<CXX_COMPILER_ID:GNU,Clang>:-Wall -Wextra -Wno-unused-parameter>
)

add_executable(puppet_api_example examples/api_example.cpp)
target_link_libraries(puppet_api_example PRIVATE puppet_archive)
target_compile_options(puppet_api_example PRIVATE
    $<$<CXX_COMPILER_ID:GNU,Clang>:-Wall -Wextra -Wno-unused-parameter>
)

enable_testing()
add_test(NAME kernel_unit_tests COMMAND puppet_tests)

include(CMakePackageConfigHelpers)

install(TARGETS puppet_archive EXPORT puppet_archiveTargets
    ARCHIVE DESTINATION ${CMAKE_INSTALL_LIBDIR}
    LIBRARY DESTINATION ${CMAKE_INSTALL_LIBDIR}
    RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR})
install(TARGETS puppet_cli puppet_api_example
    RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR})
install(FILES include/puppet_archive/puppet_archive.hpp
    DESTINATION ${CMAKE_INSTALL_INCLUDEDIR}/puppet_archive)

set(PACKAGE_VERSION ${PROJECT_VERSION})
configure_package_config_file(
    ${CMAKE_CURRENT_SOURCE_DIR}/cmake/puppet_archiveConfig.cmake.in
    ${CMAKE_CURRENT_BINARY_DIR}/puppet_archiveConfig.cmake
    INSTALL_DESTINATION ${CMAKE_INSTALL_LIBDIR}/cmake/puppet_archive)
write_basic_package_version_file(
    ${CMAKE_CURRENT_BINARY_DIR}/puppet_archiveConfigVersion.cmake
    VERSION ${PROJECT_VERSION}
    COMPATIBILITY SameMajorVersion)
install(EXPORT puppet_archiveTargets
    NAMESPACE puppet_archive::
    DESTINATION ${CMAKE_INSTALL_LIBDIR}/cmake/puppet_archive)
install(FILES
    ${CMAKE_CURRENT_BINARY_DIR}/puppet_archiveConfig.cmake
    ${CMAKE_CURRENT_BINARY_DIR}/puppet_archiveConfigVersion.cmake
    DESTINATION ${CMAKE_INSTALL_LIBDIR}/cmake/puppet_archive)
