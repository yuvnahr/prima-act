cmake_minimum_required(VERSION 3.20)
project(prima_act LANGUAGES CXX)

find_package(Python3 3.14...<3.15 REQUIRED COMPONENTS Interpreter)
execute_process(COMMAND "${Python3_EXECUTABLE}" -c "import sys; raise SystemExit(sys.implementation.name != 'cpython')"
                RESULT_VARIABLE python_check)
if(NOT python_check STREQUAL "0")
    message(FATAL_ERROR "PRIMA-ACT verification requires CPython 3.14.x")
endif()

include(CTest)
set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)
add_library(prima_act_native SHARED live.cpp prefix.cpp confirmation.cpp vendor/temporal/controller.cpp)
target_compile_definitions(prima_act_native PRIVATE PRIMA_BUILD)
set_target_properties(prima_act_native PROPERTIES CXX_VISIBILITY_PRESET hidden VISIBILITY_INLINES_HIDDEN YES)
if(MINGW)
    target_link_options(prima_act_native PRIVATE -static -Wl,--no-insert-timestamp)
endif()

if(BUILD_TESTING)
    find_package(Threads REQUIRED)
    add_executable(prima_native_tests tests.cpp)
    target_link_libraries(prima_native_tests PRIVATE prima_act_native Threads::Threads)
    add_test(NAME prima_native_tests COMMAND prima_native_tests)
    add_executable(prima_prefix_parity prefix_parity.cpp)
    if(MINGW)
        target_link_options(prima_prefix_parity PRIVATE -static)
    endif()
    add_test(NAME prima_prefix_parity COMMAND ${CMAKE_COMMAND} -E env
             "PYTHONPATH=${CMAKE_CURRENT_SOURCE_DIR}/../src" "${Python3_EXECUTABLE}"
             "${CMAKE_CURRENT_SOURCE_DIR}/../tests/prefix_parity.py" "$<TARGET_FILE:prima_prefix_parity>")
endif()
