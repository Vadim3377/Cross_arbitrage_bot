cmake_minimum_required(VERSION 3.16)
project(solver C CXX)  # C only for the zlib fallback build

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()
set(CMAKE_CXX_FLAGS_RELEASE "-O2")

include(FetchContent)
FetchContent_Declare(
  json
  URL https://github.com/nlohmann/json/releases/download/v3.11.3/json.tar.xz
  DOWNLOAD_EXTRACT_TIMESTAMP TRUE
)
FetchContent_MakeAvailable(json)

# zlib reads gzip-compressed snapshots (.json.gz). Use the system zlib if
# there is one (MSYS2, Linux and macOS ship it); otherwise build it from source.
find_package(ZLIB QUIET)
if(NOT ZLIB_FOUND)
  FetchContent_Declare(
    zlib
    URL https://github.com/madler/zlib/releases/download/v1.3.1/zlib-1.3.1.tar.gz
    DOWNLOAD_EXTRACT_TIMESTAMP TRUE
  )
  set(ZLIB_BUILD_EXAMPLES OFF CACHE BOOL "" FORCE)
  FetchContent_MakeAvailable(zlib)
  add_library(ZLIB::ZLIB ALIAS zlibstatic)
  target_include_directories(zlibstatic INTERFACE ${zlib_SOURCE_DIR} ${zlib_BINARY_DIR})
endif()

add_executable(solver
  src/main.cpp
  src/snapshot.cpp
  src/graph.cpp
  src/cycles.cpp
  src/dfs.cpp
  src/bellman_ford.cpp
  src/hop_dp.cpp
  src/pruned.cpp
)
target_link_libraries(solver PRIVATE nlohmann_json::nlohmann_json ZLIB::ZLIB)

# A MinGW build otherwise depends on libstdc++/libgcc DLLs from the compiler's
# folder. If that folder is not on PATH, Windows fails to load solver.exe and
# it exits without printing anything. Static linking removes the dependency.
if(MINGW)
  target_link_options(solver PRIVATE -static-libgcc -static-libstdc++ -static)
endif()
