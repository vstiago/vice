int add(int a, int b) {
    int sum = a + b;
    if (sum > 10) {
        return sum * 2;
    }
    return sum;
}

int main(void) {
    return add(3, 8);
}
