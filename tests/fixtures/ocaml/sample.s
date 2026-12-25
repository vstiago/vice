	.file	1 "math.ml"
	.text
	.globl	camlMath__add_123
	.type	camlMath__add_123,@function
camlMath__add_123:
	.loc	1 1 0
	leaq	-1(%rax,%rbx), %rax
	ret
	.size	camlMath__add_123, .-camlMath__add_123
	.globl	camlMath__entry
camlMath__entry:
	movq	$1, %rax
	ret
