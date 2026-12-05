#include "bridge.h"

#include <cstdio>
#include <string>

#include "uv.h"

int main() {
    DemoConfig cfg{4, 2.5, 0x1u};
    std::string json = demo_describe(cfg);
    std::printf("principle-demo libuv=%s config=%s\n", uv_version_string(), json.c_str());
    return 0;
}
