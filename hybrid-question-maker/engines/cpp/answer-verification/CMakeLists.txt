cmake_minimum_required(VERSION 3.16)
project(hqm_answer_verification_cpp VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()
add_compile_options(-Wall -Wextra -Wpedantic)

add_executable(hqm_answer_verification_cpp src/main.cpp)
target_include_directories(hqm_answer_verification_cpp PRIVATE include)

enable_testing()
add_executable(test_protocol tests/test_protocol.cpp)
target_include_directories(test_protocol PRIVATE include)
add_test(NAME protocol COMMAND test_protocol)

add_executable(test_vectors tests/test_vectors.cpp)
target_include_directories(test_vectors PRIVATE include)
target_compile_definitions(test_vectors PRIVATE VECTORS_PATH="${CMAKE_CURRENT_SOURCE_DIR}/../../../shared/contracts/verification-vectors.json")
add_test(NAME vectors COMMAND test_vectors)
