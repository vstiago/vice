	.text
	.file	1 "math.zig"
	.globl	add
	.type	add,@function
add:
	.loc	1 2 5 prologue_end
	leal	(%rdi,%rsi), %eax
	retq
