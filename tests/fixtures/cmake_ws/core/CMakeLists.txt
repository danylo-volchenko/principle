cmake_minimum_required(VERSION 3.20)
project(core LANGUAGES CXX)

add_library(core STATIC src/core.cpp src/helper_a.cpp src/helper_b.cpp)
target_include_directories(core PUBLIC ${CMAKE_CURRENT_SOURCE_DIR}/include)

if(TARGET gen_generated)
  target_link_libraries(core PUBLIC gen_generated)
  target_compile_definitions(core PRIVATE CORE_HAS_GENERATED=1)
  add_dependencies(core gen_generated)
endif()
