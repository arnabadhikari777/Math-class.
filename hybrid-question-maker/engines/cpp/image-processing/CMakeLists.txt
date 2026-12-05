cmake_minimum_required(VERSION 3.16)
project(hqm_image_processing VERSION 0.2.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
if(NOT CMAKE_BUILD_TYPE AND NOT CMAKE_CONFIGURATION_TYPES)
  set(CMAKE_BUILD_TYPE Release)
endif()

# OpenCV (core, imgproc, imgcodecs, photo). Nothing is downloaded by this file.
find_package(OpenCV REQUIRED COMPONENTS core imgproc imgcodecs photo)

add_library(hqm_image_lib STATIC src/image_engine.cpp)
target_include_directories(hqm_image_lib PUBLIC include ${OpenCV_INCLUDE_DIRS})
target_link_libraries(hqm_image_lib PUBLIC ${OpenCV_LIBS})

add_executable(image_processing src/main.cpp)
target_link_libraries(image_processing PRIVATE hqm_image_lib)
if(MSVC)
  target_compile_options(hqm_image_lib PRIVATE /W4)
else()
  target_compile_options(hqm_image_lib PRIVATE -Wall -Wextra -Wpedantic)
  target_compile_options(image_processing PRIVATE -Wall -Wextra -Wpedantic)
endif()

# Tests are optional: the Docker build context omits tests/ (see .dockerignore), so only configure them when the sources exist.
if(EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_protocol.cpp" AND EXISTS "${CMAKE_CURRENT_SOURCE_DIR}/tests/test_operations.cpp")
  enable_testing()
  add_executable(test_protocol tests/test_protocol.cpp)
  target_include_directories(test_protocol PRIVATE include)
  add_test(NAME protocol COMMAND test_protocol)

  add_executable(test_operations tests/test_operations.cpp)
  target_link_libraries(test_operations PRIVATE hqm_image_lib)
  target_compile_definitions(test_operations PRIVATE HQM_FIXTURES_DIR="${CMAKE_CURRENT_SOURCE_DIR}/../../../shared/fixtures")
  add_test(NAME operations COMMAND test_operations)
endif()
