public class MathDemo {
    public static int square(int x) {
        return x * x;
    }

    public static int sumLoop(int n) {
        int acc = 0;
        for (int i = 0; i < n; i++) {
            acc += i;
        }
        return acc;
    }
}
