#ifndef ABI_V2_CONFIG_H
#define ABI_V2_CONFIG_H

struct Config {
    int a;
    double b;
    int c;
    int d;
};

int config_area(const Config &cfg);

#endif
