file(MAKE_DIRECTORY "${OUT_DIR}")

file(WRITE "${OUT_DIR}/generated.h" [=[
#ifndef GENERATED_H
#define GENERATED_H

#ifdef __cplusplus
extern "C" {
#endif

int gen_value(void);

#ifdef __cplusplus
}
#endif

#endif
]=])

file(WRITE "${OUT_DIR}/generated.cpp" [=[
extern "C" int gen_value(void) { return 42; }
]=])
