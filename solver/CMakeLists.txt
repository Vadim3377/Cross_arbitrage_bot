cmake_minimum_required(VERSION 3.16)
project(solver CXX)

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
target_link_libraries(solver PRIVATE nlohmann_json::nlohmann_json)

# A MinGW build otherwise depends on libstdc++/libgcc DLLs from the compiler's
# folder. If that folder is not on PATH, Windows fails to load solver.exe and
# it exits without printing anything. Static linking removes the dependency.
if(MINGW)
  target_link_options(solver PRIVATE -static-libgcc -static-libstdc++ -static)
endif()
