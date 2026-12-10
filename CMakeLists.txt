cmake_minimum_required(VERSION 3.16)
project(wxreduce CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

add_compile_options(-Wall -Wextra)

add_library(wxcore
  src/kernel.cpp
  src/refcheck.cpp
)
target_include_directories(wxcore PUBLIC include src)

add_executable(wxgen tools/wxgen.cpp)
target_link_libraries(wxgen PRIVATE wxcore)

add_executable(wxcheck tools/wxcheck.cpp)
target_link_libraries(wxcheck PRIVATE wxcore)

add_executable(wxbench tools/wxbench.cpp)
target_link_libraries(wxbench PRIVATE wxcore)

add_executable(wxtest tests/test_kernel.cpp)
target_link_libraries(wxtest PRIVATE wxcore)

enable_testing()
add_test(NAME wxtest COMMAND wxtest)
