	.intel_syntax noprefix
	.file	"math_c.c"
	.text
	.globl	add                             # -- Begin function add
	.prefalign	4, .Lfunc_end0, nop
	.type	add,@function
add:                                    # @add
.Lfunc_begin0:
	.file	1 "." "tests/fixtures/sources/math_c.c"
	.loc	1 1 0                           # tests/fixtures/sources/math_c.c:1:0
	.cfi_startproc
# %bb.0:
	push	rbp
	.cfi_def_cfa_offset 16
	.cfi_offset rbp, -16
	mov	rbp, rsp
	.cfi_def_cfa_register rbp
	mov	dword ptr [rbp - 8], edi
	mov	dword ptr [rbp - 12], esi
.Ltmp0:
	.loc	1 2 15 prologue_end             # tests/fixtures/sources/math_c.c:2:15
	mov	eax, dword ptr [rbp - 8]
	.loc	1 2 17 is_stmt 0                # tests/fixtures/sources/math_c.c:2:17
	add	eax, dword ptr [rbp - 12]
	.loc	1 2 9                           # tests/fixtures/sources/math_c.c:2:9
	mov	dword ptr [rbp - 16], eax
	.loc	1 3 13 is_stmt 1                # tests/fixtures/sources/math_c.c:3:13
	cmp	dword ptr [rbp - 16], 10
	jle	.LBB0_2
# %bb.1:
	.loc	1 4 16                          # tests/fixtures/sources/math_c.c:4:16
	mov	eax, dword ptr [rbp - 16]
	.loc	1 4 20 is_stmt 0                # tests/fixtures/sources/math_c.c:4:20
	shl	eax
	.loc	1 4 9                           # tests/fixtures/sources/math_c.c:4:9
	mov	dword ptr [rbp - 4], eax
	jmp	.LBB0_3
.LBB0_2:
	.loc	1 6 12 is_stmt 1                # tests/fixtures/sources/math_c.c:6:12
	mov	eax, dword ptr [rbp - 16]
	.loc	1 6 5 is_stmt 0                 # tests/fixtures/sources/math_c.c:6:5
	mov	dword ptr [rbp - 4], eax
.LBB0_3:
	.loc	1 7 1 is_stmt 1                 # tests/fixtures/sources/math_c.c:7:1
	mov	eax, dword ptr [rbp - 4]
	.loc	1 7 1 epilogue_begin is_stmt 0  # tests/fixtures/sources/math_c.c:7:1
	pop	rbp
	.cfi_def_cfa rsp, 8
	ret
.Ltmp1:
.Lfunc_end0:
	.size	add, .Lfunc_end0-add
	.cfi_endproc
                                        # -- End function
	.globl	main                            # -- Begin function main
	.prefalign	4, .Lfunc_end1, nop
	.type	main,@function
main:                                   # @main
.Lfunc_begin1:
	.loc	1 9 0 is_stmt 1                 # tests/fixtures/sources/math_c.c:9:0
	.cfi_startproc
# %bb.0:
	push	rbp
	.cfi_def_cfa_offset 16
	.cfi_offset rbp, -16
	mov	rbp, rsp
	.cfi_def_cfa_register rbp
	sub	rsp, 16
	mov	dword ptr [rbp - 4], 0
.Ltmp2:
	.loc	1 10 12 prologue_end            # tests/fixtures/sources/math_c.c:10:12
	mov	edi, 3
	mov	esi, 8
	call	add
	.loc	1 10 5 epilogue_begin is_stmt 0 # tests/fixtures/sources/math_c.c:10:5
	add	rsp, 16
	pop	rbp
	.cfi_def_cfa rsp, 8
	ret
.Ltmp3:
.Lfunc_end1:
	.size	main, .Lfunc_end1-main
	.cfi_endproc
                                        # -- End function
	.section	.debug_abbrev,"",@progbits
	.byte	1                               # Abbreviation Code
	.byte	17                              # DW_TAG_compile_unit
	.byte	0                               # DW_CHILDREN_no
	.byte	37                              # DW_AT_producer
	.byte	14                              # DW_FORM_strp
	.byte	19                              # DW_AT_language
	.byte	5                               # DW_FORM_data2
	.byte	3                               # DW_AT_name
	.byte	14                              # DW_FORM_strp
	.byte	16                              # DW_AT_stmt_list
	.byte	23                              # DW_FORM_sec_offset
	.byte	27                              # DW_AT_comp_dir
	.byte	14                              # DW_FORM_strp
	.byte	17                              # DW_AT_low_pc
	.byte	1                               # DW_FORM_addr
	.byte	18                              # DW_AT_high_pc
	.byte	6                               # DW_FORM_data4
	.byte	0                               # EOM(1)
	.byte	0                               # EOM(2)
	.byte	0                               # EOM(3)
	.section	.debug_info,"",@progbits
.Lcu_begin0:
	.long	.Ldebug_info_end0-.Ldebug_info_start0 # Length of Unit
.Ldebug_info_start0:
	.short	4                               # DWARF version number
	.long	.debug_abbrev                   # Offset Into Abbrev. Section
	.byte	8                               # Address Size (in bytes)
	.byte	1                               # Abbrev [1] 0xb:0x1f DW_TAG_compile_unit
	.long	.Linfo_string0                  # DW_AT_producer
	.short	29                              # DW_AT_language
	.long	.Linfo_string1                  # DW_AT_name
	.long	.Lline_table_start0             # DW_AT_stmt_list
	.long	.Linfo_string2                  # DW_AT_comp_dir
	.quad	.Lfunc_begin0                   # DW_AT_low_pc
	.long	.Lfunc_end1-.Lfunc_begin0       # DW_AT_high_pc
.Ldebug_info_end0:
	.section	.debug_str,"MS",@progbits,1
.Linfo_string0:
	.asciz	"clang version 23.1.7 (https://github.com/llvm/llvm-project 6532c21545b74e8dbc62183785d397da73e2442e)" # string offset=0 ; clang version 23.1.7 (https://github.com/llvm/llvm-project 6532c21545b74e8dbc62183785d397da73e2442e)
.Linfo_string1:
	.asciz	"tests/fixtures/sources\\math_c.c" # string offset=101 ; tests/fixtures/sources\math_c.c
.Linfo_string2:
	.asciz	"."                             # string offset=133 ; .
	.ident	"clang version 23.1.7 (https://github.com/llvm/llvm-project 6532c21545b74e8dbc62183785d397da73e2442e)"
	.section	".note.GNU-stack","",@progbits
	.addrsig
	.addrsig_sym add
	.section	.debug_line,"",@progbits
.Lline_table_start0:
