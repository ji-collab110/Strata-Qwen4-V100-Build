# Included via CMAKE_PROJECT_INCLUDE at every project() call, including
# nested try_compile projects. Forces CMP0125 OLD so find_* on already-set
# variables takes the no-op path instead of the crashing normalization path.
if(POLICY CMP0125)
  cmake_policy(SET CMP0125 OLD)
endif()
