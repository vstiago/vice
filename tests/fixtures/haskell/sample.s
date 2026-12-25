==================== Native code ====================
	.file	1 "Main.hs"
	.text
	.globl	Main_add_info
Main_add_info:
	.loc	1 2 1
	addq	%rsi, %rdi
	movq	%rdi, %rax
	jmp	*0(%rbp)
