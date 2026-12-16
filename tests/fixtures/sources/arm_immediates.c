struct vice_pair {
    int a, b, c;
};

int load_field(struct vice_pair *p) {
    return p->c + 42;
}

const char *describe(int i) {
    switch (i) {
    case 0: return "zero";
    case 1: return "one # hash";
    case 2: return "two; semi";
    case 3: return "three @ at";
    case 4: return "four // slash";
    default: return "many";
    }
}
