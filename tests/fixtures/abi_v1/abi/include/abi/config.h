#ifndef ABI_V1_CONFIG_H
#define ABI_V1_CONFIG_H

struct Config {
    int a;
    int b;
    double c;
};

int config_area(const Config &cfg);

#endif
