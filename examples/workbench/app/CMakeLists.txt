cmake_minimum_required(VERSION 3.20)
project(principle_demo LANGUAGES C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
set(ENABLE_CJSON_TEST OFF CACHE BOOL "" FORCE)
set(LIBUV_BUILD_TESTS OFF CACHE BOOL "" FORCE)
set(LIBUV_BUILD_BENCH OFF CACHE BOOL "" FORCE)
set(LIBUV_BUILD_SHARED OFF CACHE BOOL "" FORCE)

get_filename_component(DEPS "${CMAKE_CURRENT_SOURCE_DIR}/../../sources" REALPATH)

add_subdirectory("${DEPS}/cjson" "${CMAKE_BINARY_DIR}/cjson")
add_subdirectory("${DEPS}/libuv" "${CMAKE_BINARY_DIR}/libuv")
target_include_directories(cjson PUBLIC "${DEPS}/cjson")

add_library(demo_bridge STATIC src/bridge.cpp)
target_include_directories(demo_bridge PUBLIC "${CMAKE_CURRENT_SOURCE_DIR}/include" "${DEPS}/cjson")

add_executable(principle_demo src/main.cpp)
target_link_libraries(principle_demo PRIVATE demo_bridge cjson libuv::libuv)
