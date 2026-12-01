cmake_minimum_required(VERSION 3.20)
project(abi LANGUAGES CXX)

set(CMAKE_EXPORT_COMPILE_COMMANDS ON)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)

add_library(abi STATIC src/abi.cpp)
target_include_directories(abi PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)
