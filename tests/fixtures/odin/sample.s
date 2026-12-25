	.file	1 "math.odin"
	.text
	.globl	math.add
	.type	math.add,@function
math.add:
	.loc	1 3 5
	leaq	(%rdi,%rsi), %rax
	ret
	.size	math.add, .-math.add
