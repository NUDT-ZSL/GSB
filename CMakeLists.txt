cmake_minimum_required(VERSION 3.16)
project(birdsum LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()
set(CMAKE_CXX_FLAGS_RELEASE "-O3 -DNDEBUG" CACHE STRING "" FORCE)

add_compile_options(-Wall -Wextra -Wpedantic)

add_library(birdsum_core
  src/parse.cpp
  src/stats.cpp
  src/analyze.cpp
  src/generate.cpp
  src/output.cpp
)
target_include_directories(birdsum_core PUBLIC include)

add_executable(birdsum src/main.cpp)
target_link_libraries(birdsum PRIVATE birdsum_core)

add_executable(gen_corpus tools/gen_corpus.cpp)
target_link_libraries(gen_corpus PRIVATE birdsum_core)

add_executable(check_acceptance tools/check_acceptance.cpp)
target_link_libraries(check_acceptance PRIVATE birdsum_core)

enable_testing()
add_executable(birdsum_tests tests/test_core.cpp)
target_link_libraries(birdsum_tests PRIVATE birdsum_core)
add_test(NAME birdsum_core COMMAND birdsum_tests)

install(TARGETS birdsum gen_corpus check_acceptance RUNTIME DESTINATION bin)
