extern "C" int vice_ext(int);

namespace vice_demo {

const char *name(int i) {
    if (i > 0) {
        return "positive";
    }
    return "non-positive";
}

int dispatch(int op, int a, int b) {
    switch (op) {
    case 0: return vice_ext(a + b);
    case 1: return vice_ext(a - b) * 3;
    case 2: return vice_ext(a * b) + 7;
    case 3: return vice_ext(a / b) - 1;
    case 4: return vice_ext(a ^ b) << 2;
    default: return 0;
    }
}

}  // namespace vice_demo
