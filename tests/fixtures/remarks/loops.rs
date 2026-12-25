pub fn sum(v: &[f32]) -> f32 {
    let mut s = 0.0;
    for x in v { s += *x; }
    s
}
#[inline(never)]
pub fn add(a: &mut [i32], b: &[i32]) { for i in 0..a.len() { a[i] += b[i]; } }
