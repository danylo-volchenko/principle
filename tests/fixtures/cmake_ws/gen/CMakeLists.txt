cmake_minimum_required(VERSION 3.20)
project(gen LANGUAGES CXX)

set(GEN_DIR ${CMAKE_CURRENT_BINARY_DIR})

add_custom_command(
  OUTPUT ${GEN_DIR}/generated.h ${GEN_DIR}/generated.cpp
  COMMAND ${CMAKE_COMMAND} -DOUT_DIR=${GEN_DIR} -P ${CMAKE_CURRENT_SOURCE_DIR}/gen_script.cmake
  DEPENDS ${CMAKE_CURRENT_SOURCE_DIR}/gen_script.cmake
  COMMENT "Generating generated.h and generated.cpp"
)

add_custom_target(gen_generate DEPENDS ${GEN_DIR}/generated.h ${GEN_DIR}/generated.cpp)

add_library(gen_generated STATIC ${GEN_DIR}/generated.cpp)
add_dependencies(gen_generated gen_generate)
target_include_directories(gen_generated PUBLIC ${GEN_DIR})
