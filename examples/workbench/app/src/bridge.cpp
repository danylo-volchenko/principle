#include "bridge.h"

#include "cJSON.h"

std::string demo_describe(const DemoConfig& cfg) {
    cJSON* root = cJSON_CreateObject();
    cJSON_AddNumberToObject(root, "workers", cfg.workers);
    cJSON_AddNumberToObject(root, "timeout", cfg.timeout_seconds);
    cJSON_AddNumberToObject(root, "flags", cfg.flags);
    char* text = cJSON_PrintUnformatted(root);
    std::string out = text ? text : "{}";
    cJSON_free(text);
    cJSON_Delete(root);
    return out;
}
