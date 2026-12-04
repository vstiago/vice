namespace vice_demo {

int square(int x) {
    return x * x;
}

int compute(int a, int b) {
    if (a > b) {
        return square(a) + b;
    }
    return square(b) - a;
}

}  // namespace vice_demo
