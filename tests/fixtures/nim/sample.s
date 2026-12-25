	.file	1 "math.nim"
	.text
	.globl	add__math_u1
	.type	add__math_u1,@function
add__math_u1:
	.loc	1 2 3
	leaq	(%rdi,%rsi), %rax
	ret
	.size	add__math_u1, .-add__math_u1
