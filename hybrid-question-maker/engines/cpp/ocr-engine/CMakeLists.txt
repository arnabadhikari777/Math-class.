cmake_minimum_required(VERSION 3.16)
project(hqm_ocr_engine VERSION 0.2.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release)
endif()

# Tesseract C++ API + Leptonica through pkg-config (apt: libtesseract-dev libleptonica-dev). Nothing is downloaded.
find_package(PkgConfig REQUIRED)
pkg_check_modules(TESS REQUIRED IMPORTED_TARGET tesseract lept)

add_library(hqm_ocr_lib STATIC src/ocr_engine.cpp)
target_include_directories(hqm_ocr_lib PUBLIC include)
target_link_libraries(hqm_ocr_lib PUBLIC PkgConfig::TESS)

add_executable(ocr_engine src/main.cpp)
target_link_libraries(ocr_engine PRIVATE hqm_ocr_lib)
if(MSVC)
  target_compile_options(hqm_ocr_lib PRIVATE /W4)
else()
  target_compile_options(hqm_ocr_lib PRIVATE -Wall -Wextra -Wpedantic)
  target_compile_options(ocr_engine PRIVATE -Wall -Wextra -Wpedantic)
endif()

# Tests are optional: the Docker build context omits tests/ (see .dockerignore), so only configure them when the sources exist.
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_protocol.cpp" AND EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_operations.cpp")
  enable_testing()
  add_executable(test_protocol tests/test_protocol.cpp)
  target_include_directories(test_protocol PRIVATE include)
  add_test(NAME protocol COMMAND test_protocol)

  add_executable(test_operations tests/test_operations.cpp)
  target_link_libraries(test_operations PRIVATE hqm_ocr_lib)
  target_compile_definitions(test_operations PRIVATE HQM_FIXTURES_DIR="${CMAKE_CURRENT_SOURCE_DIR}/../../../shared/fixtures")
  add_test(NAME operations COMMAND test_operations)
endif()
