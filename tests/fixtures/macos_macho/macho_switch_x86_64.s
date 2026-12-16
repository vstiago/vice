	.section	__TEXT,__text,regular,pure_instructions
	.macosx_version_min 10, 4
	.file	1 "." "tests/fixtures/sources/macho_switch.cpp"
	.globl	__ZN9vice_demo4nameEi           ## -- Begin function _ZN9vice_demo4nameEi
	.p2align	4, 0x90
__ZN9vice_demo4nameEi:                  ## @_ZN9vice_demo4nameEi
Lfunc_begin0:
	.loc	1 5 0                           ## tests/fixtures/sources/macho_switch.cpp:5:0
	.cfi_startproc
## %bb.0:
	##DEBUG_VALUE: name:i <- $edi
	pushq	%rbp
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
	movq	%rsp, %rbp
	.cfi_def_cfa_register %rbp
Ltmp0:
	.loc	1 6 11 prologue_end             ## tests/fixtures/sources/macho_switch.cpp:6:11
	testl	%edi, %edi
Ltmp1:
	.loc	1 0 0 is_stmt 0                 ## tests/fixtures/sources/macho_switch.cpp:0:0
	leaq	L_.str(%rip), %rcx
	leaq	L_.str.1(%rip), %rax
	cmovgq	%rcx, %rax
	.loc	1 10 1 epilogue_begin is_stmt 1 ## tests/fixtures/sources/macho_switch.cpp:10:1
	popq	%rbp
	retq
Ltmp2:
Lfunc_end0:
	.cfi_endproc
                                        ## -- End function
	.globl	__ZN9vice_demo8dispatchEiii     ## -- Begin function _ZN9vice_demo8dispatchEiii
	.p2align	4, 0x90
__ZN9vice_demo8dispatchEiii:            ## @_ZN9vice_demo8dispatchEiii
Lfunc_begin1:
	.loc	1 12 0                          ## tests/fixtures/sources/macho_switch.cpp:12:0
	.cfi_startproc
## %bb.0:
	##DEBUG_VALUE: dispatch:op <- $edi
	##DEBUG_VALUE: dispatch:a <- $esi
	##DEBUG_VALUE: dispatch:b <- $edx
	pushq	%rbp
	.cfi_def_cfa_offset 16
	.cfi_offset %rbp, -16
	movq	%rsp, %rbp
	.cfi_def_cfa_register %rbp
Ltmp3:
	.loc	1 13 5 prologue_end             ## tests/fixtures/sources/macho_switch.cpp:13:5
	cmpl	$4, %edi
	ja	LBB1_1
Ltmp4:
## %bb.2:
	##DEBUG_VALUE: dispatch:op <- $edi
	##DEBUG_VALUE: dispatch:a <- $esi
	##DEBUG_VALUE: dispatch:b <- $edx
	.loc	1 0 5 is_stmt 0                 ## tests/fixtures/sources/macho_switch.cpp:0:5
	movl	%edi, %eax
	leaq	LJTI1_0(%rip), %rcx
	.loc	1 13 5                          ## tests/fixtures/sources/macho_switch.cpp:13:5
	movslq	(%rcx,%rax,4), %rax
	addq	%rcx, %rax
	jmpq	*%rax
Ltmp5:
LBB1_3:
	##DEBUG_VALUE: dispatch:op <- $edi
	##DEBUG_VALUE: dispatch:a <- $esi
	##DEBUG_VALUE: dispatch:b <- $edx
	.loc	1 14 31 is_stmt 1               ## tests/fixtures/sources/macho_switch.cpp:14:31
	addl	%esi, %edx
Ltmp6:
	##DEBUG_VALUE: dispatch:b <- [DW_OP_LLVM_entry_value 1] $edx
	.loc	1 14 20 is_stmt 0               ## tests/fixtures/sources/macho_switch.cpp:14:20
	movl	%edx, %edi
Ltmp7:
	##DEBUG_VALUE: dispatch:op <- [DW_OP_LLVM_entry_value 1] $edi
	.loc	1 14 20 epilogue_begin          ## tests/fixtures/sources/macho_switch.cpp:14:20
	popq	%rbp
	jmp	_vice_ext                       ## TAILCALL
Ltmp8:
LBB1_7:
	##DEBUG_VALUE: dispatch:op <- $edi
	##DEBUG_VALUE: dispatch:a <- $esi
	##DEBUG_VALUE: dispatch:b <- $edx
	.loc	1 18 31 is_stmt 1               ## tests/fixtures/sources/macho_switch.cpp:18:31
	xorl	%esi, %edx
Ltmp9:
	##DEBUG_VALUE: dispatch:b <- [DW_OP_LLVM_entry_value 1] $edx
	.loc	1 18 20 is_stmt 0               ## tests/fixtures/sources/macho_switch.cpp:18:20
	movl	%edx, %edi
Ltmp10:
	##DEBUG_VALUE: dispatch:op <- [DW_OP_LLVM_entry_value 1] $edi
	callq	_vice_ext
Ltmp11:
	##DEBUG_VALUE: dispatch:a <- [DW_OP_LLVM_entry_value 1] $esi
	.loc	1 18 36                         ## tests/fixtures/sources/macho_switch.cpp:18:36
	shll	$2, %eax
Ltmp12:
	.loc	1 21 1 epilogue_begin is_stmt 1 ## tests/fixtures/sources/macho_switch.cpp:21:1
	popq	%rbp
	retq
Ltmp13:
LBB1_5:
	##DEBUG_VALUE: dispatch:op <- $edi
	##DEBUG_VALUE: dispatch:a <- $esi
	##DEBUG_VALUE: dispatch:b <- $edx
	.loc	1 16 31                         ## tests/fixtures/sources/macho_switch.cpp:16:31
	imull	%esi, %edx
Ltmp14:
	##DEBUG_VALUE: dispatch:b <- [DW_OP_LLVM_entry_value 1] $edx
	.loc	1 16 20 is_stmt 0               ## tests/fixtures/sources/macho_switch.cpp:16:20
	movl	%edx, %edi
Ltmp15:
	##DEBUG_VALUE: dispatch:op <- [DW_OP_LLVM_entry_value 1] $edi
	callq	_vice_ext
Ltmp16:
	##DEBUG_VALUE: dispatch:a <- [DW_OP_LLVM_entry_value 1] $esi
	.loc	1 16 36                         ## tests/fixtures/sources/macho_switch.cpp:16:36
	addl	$7, %eax
Ltmp17:
	.loc	1 21 1 epilogue_begin is_stmt 1 ## tests/fixtures/sources/macho_switch.cpp:21:1
	popq	%rbp
	retq
Ltmp18:
LBB1_6:
	##DEBUG_VALUE: dispatch:op <- $edi
	##DEBUG_VALUE: dispatch:a <- $esi
	##DEBUG_VALUE: dispatch:b <- $edx
	.loc	1 17 31                         ## tests/fixtures/sources/macho_switch.cpp:17:31
	movl	%esi, %eax
	movl	%edx, %ecx
	cltd
Ltmp19:
	##DEBUG_VALUE: dispatch:b <- $ecx
	idivl	%ecx
	.loc	1 17 20 is_stmt 0               ## tests/fixtures/sources/macho_switch.cpp:17:20
	movl	%eax, %edi
Ltmp20:
	##DEBUG_VALUE: dispatch:op <- [DW_OP_LLVM_entry_value 1] $edi
	callq	_vice_ext
Ltmp21:
	##DEBUG_VALUE: dispatch:b <- [DW_OP_LLVM_entry_value 1] $edx
	##DEBUG_VALUE: dispatch:a <- [DW_OP_LLVM_entry_value 1] $esi
	.loc	1 17 36                         ## tests/fixtures/sources/macho_switch.cpp:17:36
	decl	%eax
Ltmp22:
	.loc	1 21 1 epilogue_begin is_stmt 1 ## tests/fixtures/sources/macho_switch.cpp:21:1
	popq	%rbp
	retq
Ltmp23:
LBB1_4:
	##DEBUG_VALUE: dispatch:op <- $edi
	##DEBUG_VALUE: dispatch:a <- $esi
	##DEBUG_VALUE: dispatch:b <- $edx
	.loc	1 15 31                         ## tests/fixtures/sources/macho_switch.cpp:15:31
	subl	%edx, %esi
Ltmp24:
	##DEBUG_VALUE: dispatch:a <- [DW_OP_LLVM_entry_value 1] $esi
	.loc	1 15 20 is_stmt 0               ## tests/fixtures/sources/macho_switch.cpp:15:20
	movl	%esi, %edi
Ltmp25:
	##DEBUG_VALUE: dispatch:op <- [DW_OP_LLVM_entry_value 1] $edi
	callq	_vice_ext
Ltmp26:
	##DEBUG_VALUE: dispatch:b <- [DW_OP_LLVM_entry_value 1] $edx
                                        ## kill: def $eax killed $eax def $rax
	.loc	1 15 36                         ## tests/fixtures/sources/macho_switch.cpp:15:36
	leal	(%rax,%rax,2), %eax
Ltmp27:
	.loc	1 21 1 epilogue_begin is_stmt 1 ## tests/fixtures/sources/macho_switch.cpp:21:1
	popq	%rbp
	retq
Ltmp28:
LBB1_1:
	##DEBUG_VALUE: dispatch:op <- $edi
	##DEBUG_VALUE: dispatch:a <- $esi
	##DEBUG_VALUE: dispatch:b <- $edx
	.loc	1 0 1 is_stmt 0                 ## tests/fixtures/sources/macho_switch.cpp:0:1
	xorl	%eax, %eax
	.loc	1 21 1 epilogue_begin           ## tests/fixtures/sources/macho_switch.cpp:21:1
	popq	%rbp
	retq
Ltmp29:
Lfunc_end1:
	.cfi_endproc
	.p2align	2, 0x90
	.data_region jt32
.set L1_0_set_3, LBB1_3-LJTI1_0
.set L1_0_set_4, LBB1_4-LJTI1_0
.set L1_0_set_5, LBB1_5-LJTI1_0
.set L1_0_set_6, LBB1_6-LJTI1_0
.set L1_0_set_7, LBB1_7-LJTI1_0
LJTI1_0:
	.long	L1_0_set_3
	.long	L1_0_set_4
	.long	L1_0_set_5
	.long	L1_0_set_6
	.long	L1_0_set_7
	.end_data_region
                                        ## -- End function
	.section	__TEXT,__cstring,cstring_literals
L_.str:                                 ## @.str
	.asciz	"positive"

L_.str.1:                               ## @.str.1
	.asciz	"non-positive"

	.section	__DWARF,__debug_loc,regular,debug
Lsection_debug_loc:
Ldebug_loc0:
.set Lset0, Lfunc_begin1-Lfunc_begin0
	.quad	Lset0
.set Lset1, Ltmp7-Lfunc_begin0
	.quad	Lset1
	.short	1                               ## Loc expr size
	.byte	85                              ## super-register DW_OP_reg5
.set Lset2, Ltmp7-Lfunc_begin0
	.quad	Lset2
.set Lset3, Ltmp8-Lfunc_begin0
	.quad	Lset3
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	85                              ## super-register DW_OP_reg5
.set Lset4, Ltmp8-Lfunc_begin0
	.quad	Lset4
.set Lset5, Ltmp10-Lfunc_begin0
	.quad	Lset5
	.short	1                               ## Loc expr size
	.byte	85                              ## super-register DW_OP_reg5
.set Lset6, Ltmp10-Lfunc_begin0
	.quad	Lset6
.set Lset7, Ltmp13-Lfunc_begin0
	.quad	Lset7
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	85                              ## super-register DW_OP_reg5
.set Lset8, Ltmp13-Lfunc_begin0
	.quad	Lset8
.set Lset9, Ltmp15-Lfunc_begin0
	.quad	Lset9
	.short	1                               ## Loc expr size
	.byte	85                              ## super-register DW_OP_reg5
.set Lset10, Ltmp15-Lfunc_begin0
	.quad	Lset10
.set Lset11, Ltmp18-Lfunc_begin0
	.quad	Lset11
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	85                              ## super-register DW_OP_reg5
.set Lset12, Ltmp18-Lfunc_begin0
	.quad	Lset12
.set Lset13, Ltmp20-Lfunc_begin0
	.quad	Lset13
	.short	1                               ## Loc expr size
	.byte	85                              ## super-register DW_OP_reg5
.set Lset14, Ltmp20-Lfunc_begin0
	.quad	Lset14
.set Lset15, Ltmp23-Lfunc_begin0
	.quad	Lset15
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	85                              ## super-register DW_OP_reg5
.set Lset16, Ltmp23-Lfunc_begin0
	.quad	Lset16
.set Lset17, Ltmp25-Lfunc_begin0
	.quad	Lset17
	.short	1                               ## Loc expr size
	.byte	85                              ## super-register DW_OP_reg5
.set Lset18, Ltmp25-Lfunc_begin0
	.quad	Lset18
.set Lset19, Ltmp28-Lfunc_begin0
	.quad	Lset19
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	85                              ## super-register DW_OP_reg5
.set Lset20, Ltmp28-Lfunc_begin0
	.quad	Lset20
.set Lset21, Lfunc_end1-Lfunc_begin0
	.quad	Lset21
	.short	1                               ## Loc expr size
	.byte	85                              ## super-register DW_OP_reg5
	.quad	0
	.quad	0
Ldebug_loc1:
.set Lset22, Lfunc_begin1-Lfunc_begin0
	.quad	Lset22
.set Lset23, Ltmp11-Lfunc_begin0
	.quad	Lset23
	.short	1                               ## Loc expr size
	.byte	84                              ## super-register DW_OP_reg4
.set Lset24, Ltmp11-Lfunc_begin0
	.quad	Lset24
.set Lset25, Ltmp13-Lfunc_begin0
	.quad	Lset25
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	84                              ## super-register DW_OP_reg4
.set Lset26, Ltmp13-Lfunc_begin0
	.quad	Lset26
.set Lset27, Ltmp16-Lfunc_begin0
	.quad	Lset27
	.short	1                               ## Loc expr size
	.byte	84                              ## super-register DW_OP_reg4
.set Lset28, Ltmp16-Lfunc_begin0
	.quad	Lset28
.set Lset29, Ltmp18-Lfunc_begin0
	.quad	Lset29
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	84                              ## super-register DW_OP_reg4
.set Lset30, Ltmp18-Lfunc_begin0
	.quad	Lset30
.set Lset31, Ltmp21-Lfunc_begin0
	.quad	Lset31
	.short	1                               ## Loc expr size
	.byte	84                              ## super-register DW_OP_reg4
.set Lset32, Ltmp21-Lfunc_begin0
	.quad	Lset32
.set Lset33, Ltmp23-Lfunc_begin0
	.quad	Lset33
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	84                              ## super-register DW_OP_reg4
.set Lset34, Ltmp23-Lfunc_begin0
	.quad	Lset34
.set Lset35, Ltmp24-Lfunc_begin0
	.quad	Lset35
	.short	1                               ## Loc expr size
	.byte	84                              ## super-register DW_OP_reg4
.set Lset36, Ltmp24-Lfunc_begin0
	.quad	Lset36
.set Lset37, Ltmp28-Lfunc_begin0
	.quad	Lset37
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	84                              ## super-register DW_OP_reg4
.set Lset38, Ltmp28-Lfunc_begin0
	.quad	Lset38
.set Lset39, Lfunc_end1-Lfunc_begin0
	.quad	Lset39
	.short	1                               ## Loc expr size
	.byte	84                              ## super-register DW_OP_reg4
	.quad	0
	.quad	0
Ldebug_loc2:
.set Lset40, Lfunc_begin1-Lfunc_begin0
	.quad	Lset40
.set Lset41, Ltmp6-Lfunc_begin0
	.quad	Lset41
	.short	1                               ## Loc expr size
	.byte	81                              ## super-register DW_OP_reg1
.set Lset42, Ltmp6-Lfunc_begin0
	.quad	Lset42
.set Lset43, Ltmp8-Lfunc_begin0
	.quad	Lset43
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	81                              ## super-register DW_OP_reg1
.set Lset44, Ltmp8-Lfunc_begin0
	.quad	Lset44
.set Lset45, Ltmp9-Lfunc_begin0
	.quad	Lset45
	.short	1                               ## Loc expr size
	.byte	81                              ## super-register DW_OP_reg1
.set Lset46, Ltmp9-Lfunc_begin0
	.quad	Lset46
.set Lset47, Ltmp13-Lfunc_begin0
	.quad	Lset47
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	81                              ## super-register DW_OP_reg1
.set Lset48, Ltmp13-Lfunc_begin0
	.quad	Lset48
.set Lset49, Ltmp14-Lfunc_begin0
	.quad	Lset49
	.short	1                               ## Loc expr size
	.byte	81                              ## super-register DW_OP_reg1
.set Lset50, Ltmp14-Lfunc_begin0
	.quad	Lset50
.set Lset51, Ltmp18-Lfunc_begin0
	.quad	Lset51
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	81                              ## super-register DW_OP_reg1
.set Lset52, Ltmp18-Lfunc_begin0
	.quad	Lset52
.set Lset53, Ltmp19-Lfunc_begin0
	.quad	Lset53
	.short	1                               ## Loc expr size
	.byte	81                              ## super-register DW_OP_reg1
.set Lset54, Ltmp19-Lfunc_begin0
	.quad	Lset54
.set Lset55, Ltmp21-Lfunc_begin0
	.quad	Lset55
	.short	1                               ## Loc expr size
	.byte	82                              ## super-register DW_OP_reg2
.set Lset56, Ltmp21-Lfunc_begin0
	.quad	Lset56
.set Lset57, Ltmp23-Lfunc_begin0
	.quad	Lset57
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	81                              ## super-register DW_OP_reg1
.set Lset58, Ltmp23-Lfunc_begin0
	.quad	Lset58
.set Lset59, Ltmp26-Lfunc_begin0
	.quad	Lset59
	.short	1                               ## Loc expr size
	.byte	81                              ## super-register DW_OP_reg1
.set Lset60, Ltmp26-Lfunc_begin0
	.quad	Lset60
.set Lset61, Ltmp28-Lfunc_begin0
	.quad	Lset61
	.short	3                               ## Loc expr size
	.byte	163                             ## DW_OP_entry_value
	.byte	1                               ## 1
	.byte	81                              ## super-register DW_OP_reg1
.set Lset62, Ltmp28-Lfunc_begin0
	.quad	Lset62
.set Lset63, Lfunc_end1-Lfunc_begin0
	.quad	Lset63
	.short	1                               ## Loc expr size
	.byte	81                              ## super-register DW_OP_reg1
	.quad	0
	.quad	0
	.section	__DWARF,__debug_abbrev,regular,debug
Lsection_abbrev:
	.byte	1                               ## Abbreviation Code
	.byte	17                              ## DW_TAG_compile_unit
	.byte	1                               ## DW_CHILDREN_yes
	.byte	37                              ## DW_AT_producer
	.byte	14                              ## DW_FORM_strp
	.byte	19                              ## DW_AT_language
	.byte	5                               ## DW_FORM_data2
	.byte	3                               ## DW_AT_name
	.byte	14                              ## DW_FORM_strp
	.ascii	"\202|"                         ## DW_AT_LLVM_sysroot
	.byte	14                              ## DW_FORM_strp
	.byte	16                              ## DW_AT_stmt_list
	.byte	6                               ## DW_FORM_data4
	.byte	27                              ## DW_AT_comp_dir
	.byte	14                              ## DW_FORM_strp
	.ascii	"\341\177"                      ## DW_AT_APPLE_optimized
	.byte	12                              ## DW_FORM_flag
	.byte	17                              ## DW_AT_low_pc
	.byte	1                               ## DW_FORM_addr
	.byte	18                              ## DW_AT_high_pc
	.byte	1                               ## DW_FORM_addr
	.byte	0                               ## EOM(1)
	.byte	0                               ## EOM(2)
	.byte	2                               ## Abbreviation Code
	.byte	52                              ## DW_TAG_variable
	.byte	0                               ## DW_CHILDREN_no
	.byte	73                              ## DW_AT_type
	.byte	19                              ## DW_FORM_ref4
	.byte	58                              ## DW_AT_decl_file
	.byte	11                              ## DW_FORM_data1
	.byte	59                              ## DW_AT_decl_line
	.byte	11                              ## DW_FORM_data1
	.byte	2                               ## DW_AT_location
	.byte	10                              ## DW_FORM_block1
	.byte	0                               ## EOM(1)
	.byte	0                               ## EOM(2)
	.byte	3                               ## Abbreviation Code
	.byte	1                               ## DW_TAG_array_type
	.byte	1                               ## DW_CHILDREN_yes
	.byte	73                              ## DW_AT_type
	.byte	19                              ## DW_FORM_ref4
	.byte	0                               ## EOM(1)
	.byte	0                               ## EOM(2)
	.byte	4                               ## Abbreviation Code
	.byte	33                              ## DW_TAG_subrange_type
	.byte	0                               ## DW_CHILDREN_no
	.byte	73                              ## DW_AT_type
	.byte	19                              ## DW_FORM_ref4
	.byte	55                              ## DW_AT_count
	.byte	11                              ## DW_FORM_data1
	.byte	0                               ## EOM(1)
	.byte	0                               ## EOM(2)
	.byte	5                               ## Abbreviation Code
	.byte	38                              ## DW_TAG_const_type
	.byte	0                               ## DW_CHILDREN_no
	.byte	73                              ## DW_AT_type
	.byte	19                              ## DW_FORM_ref4
	.byte	0                               ## EOM(1)
	.byte	0                               ## EOM(2)
	.byte	6                               ## Abbreviation Code
	.byte	36                              ## DW_TAG_base_type
	.byte	0                               ## DW_CHILDREN_no
	.byte	3                               ## DW_AT_name
	.byte	14                              ## DW_FORM_strp
	.byte	62                              ## DW_AT_encoding
	.byte	11                              ## DW_FORM_data1
	.byte	11                              ## DW_AT_byte_size
	.byte	11                              ## DW_FORM_data1
	.byte	0                               ## EOM(1)
	.byte	0                               ## EOM(2)
	.byte	7                               ## Abbreviation Code
	.byte	36                              ## DW_TAG_base_type
	.byte	0                               ## DW_CHILDREN_no
	.byte	3                               ## DW_AT_name
	.byte	14                              ## DW_FORM_strp
	.byte	11                              ## DW_AT_byte_size
	.byte	11                              ## DW_FORM_data1
	.byte	62                              ## DW_AT_encoding
	.byte	11                              ## DW_FORM_data1
	.byte	0                               ## EOM(1)
	.byte	0                               ## EOM(2)
	.byte	8                               ## Abbreviation Code
	.byte	57                              ## DW_TAG_namespace
	.byte	1                               ## DW_CHILDREN_yes
	.byte	3                               ## DW_AT_name
	.byte	14                              ## DW_FORM_strp
	.byte	0                               ## EOM(1)
	.byte	0                               ## EOM(2)
	.byte	9                               ## Abbreviation Code
	.byte	46                              ## DW_TAG_subprogram
	.byte	1                               ## DW_CHILDREN_yes
	.byte	17                              ## DW_AT_low_pc
	.byte	1                               ## DW_FORM_addr
	.byte	18                              ## DW_AT_high_pc
	.byte	1                               ## DW_FORM_addr
	.byte	64                              ## DW_AT_frame_base
	.byte	10                              ## DW_FORM_block1
	.ascii	"\207@"                         ## DW_AT_MIPS_linkage_name
	.byte	14                              ## DW_FORM_strp
	.byte	3                               ## DW_AT_name
	.byte	14                              ## DW_FORM_strp
	.byte	58                              ## DW_AT_decl_file
	.byte	11                              ## DW_FORM_data1
	.byte	59                              ## DW_AT_decl_line
	.byte	11                              ## DW_FORM_data1
	.byte	73                              ## DW_AT_type
	.byte	19                              ## DW_FORM_ref4
	.byte	63                              ## DW_AT_external
	.byte	12                              ## DW_FORM_flag
	.ascii	"\341\177"                      ## DW_AT_APPLE_optimized
	.byte	12                              ## DW_FORM_flag
	.byte	0                               ## EOM(1)
	.byte	0                               ## EOM(2)
	.byte	10                              ## Abbreviation Code
	.byte	5                               ## DW_TAG_formal_parameter
	.byte	0                               ## DW_CHILDREN_no
	.byte	2                               ## DW_AT_location
	.byte	10                              ## DW_FORM_block1
	.byte	3                               ## DW_AT_name
	.byte	14                              ## DW_FORM_strp
	.byte	58                              ## DW_AT_decl_file
	.byte	11                              ## DW_FORM_data1
	.byte	59                              ## DW_AT_decl_line
	.byte	11                              ## DW_FORM_data1
	.byte	73                              ## DW_AT_type
	.byte	19                              ## DW_FORM_ref4
	.byte	0                               ## EOM(1)
	.byte	0                               ## EOM(2)
	.byte	11                              ## Abbreviation Code
	.byte	5                               ## DW_TAG_formal_parameter
	.byte	0                               ## DW_CHILDREN_no
	.byte	2                               ## DW_AT_location
	.byte	6                               ## DW_FORM_data4
	.byte	3                               ## DW_AT_name
	.byte	14                              ## DW_FORM_strp
	.byte	58                              ## DW_AT_decl_file
	.byte	11                              ## DW_FORM_data1
	.byte	59                              ## DW_AT_decl_line
	.byte	11                              ## DW_FORM_data1
	.byte	73                              ## DW_AT_type
	.byte	19                              ## DW_FORM_ref4
	.byte	0                               ## EOM(1)
	.byte	0                               ## EOM(2)
	.byte	12                              ## Abbreviation Code
	.byte	15                              ## DW_TAG_pointer_type
	.byte	0                               ## DW_CHILDREN_no
	.byte	73                              ## DW_AT_type
	.byte	19                              ## DW_FORM_ref4
	.byte	0                               ## EOM(1)
	.byte	0                               ## EOM(2)
	.byte	0                               ## EOM(3)
	.section	__DWARF,__debug_info,regular,debug
Lsection_info:
Lcu_begin0:
.set Lset64, Ldebug_info_end0-Ldebug_info_start0 ## Length of Unit
	.long	Lset64
Ldebug_info_start0:
	.short	2                               ## DWARF version number
.set Lset65, Lsection_abbrev-Lsection_abbrev ## Offset Into Abbrev. Section
	.long	Lset65
	.byte	8                               ## Address Size (in bytes)
	.byte	1                               ## Abbrev [1] 0xb:0x10a DW_TAG_compile_unit
	.long	0                               ## DW_AT_producer
	.short	33                              ## DW_AT_language
	.long	39                              ## DW_AT_name
	.long	79                              ## DW_AT_LLVM_sysroot
.set Lset66, Lline_table_start0-Lsection_line ## DW_AT_stmt_list
	.long	Lset66
	.long	81                              ## DW_AT_comp_dir
	.byte	1                               ## DW_AT_APPLE_optimized
	.quad	Lfunc_begin0                    ## DW_AT_low_pc
	.quad	Lfunc_end1                      ## DW_AT_high_pc
	.byte	2                               ## Abbrev [2] 0x33:0x11 DW_TAG_variable
	.long	68                              ## DW_AT_type
	.byte	1                               ## DW_AT_decl_file
	.byte	7                               ## DW_AT_decl_line
	.byte	9                               ## DW_AT_location
	.byte	3
	.quad	L_.str
	.byte	3                               ## Abbrev [3] 0x44:0xc DW_TAG_array_type
	.long	80                              ## DW_AT_type
	.byte	4                               ## Abbrev [4] 0x49:0x6 DW_TAG_subrange_type
	.long	92                              ## DW_AT_type
	.byte	9                               ## DW_AT_count
	.byte	0                               ## End Of Children Mark
	.byte	5                               ## Abbrev [5] 0x50:0x5 DW_TAG_const_type
	.long	85                              ## DW_AT_type
	.byte	6                               ## Abbrev [6] 0x55:0x7 DW_TAG_base_type
	.long	83                              ## DW_AT_name
	.byte	6                               ## DW_AT_encoding
	.byte	1                               ## DW_AT_byte_size
	.byte	7                               ## Abbrev [7] 0x5c:0x7 DW_TAG_base_type
	.long	88                              ## DW_AT_name
	.byte	8                               ## DW_AT_byte_size
	.byte	7                               ## DW_AT_encoding
	.byte	2                               ## Abbrev [2] 0x63:0x11 DW_TAG_variable
	.long	116                             ## DW_AT_type
	.byte	1                               ## DW_AT_decl_file
	.byte	9                               ## DW_AT_decl_line
	.byte	9                               ## DW_AT_location
	.byte	3
	.quad	L_.str.1
	.byte	3                               ## Abbrev [3] 0x74:0xc DW_TAG_array_type
	.long	80                              ## DW_AT_type
	.byte	4                               ## Abbrev [4] 0x79:0x6 DW_TAG_subrange_type
	.long	92                              ## DW_AT_type
	.byte	13                              ## DW_AT_count
	.byte	0                               ## End Of Children Mark
	.byte	8                               ## Abbrev [8] 0x80:0x88 DW_TAG_namespace
	.long	108                             ## DW_AT_name
	.byte	9                               ## Abbrev [9] 0x85:0x31 DW_TAG_subprogram
	.quad	Lfunc_begin0                    ## DW_AT_low_pc
	.quad	Lfunc_end0                      ## DW_AT_high_pc
	.byte	1                               ## DW_AT_frame_base
	.byte	86
	.long	123                             ## DW_AT_MIPS_linkage_name
	.long	118                             ## DW_AT_name
	.byte	1                               ## DW_AT_decl_file
	.byte	5                               ## DW_AT_decl_line
	.long	264                             ## DW_AT_type
	.byte	1                               ## DW_AT_external
	.byte	1                               ## DW_AT_APPLE_optimized
	.byte	10                              ## Abbrev [10] 0xa8:0xd DW_TAG_formal_parameter
	.byte	1                               ## DW_AT_location
	.byte	85
	.long	184                             ## DW_AT_name
	.byte	1                               ## DW_AT_decl_file
	.byte	5                               ## DW_AT_decl_line
	.long	269                             ## DW_AT_type
	.byte	0                               ## End Of Children Mark
	.byte	9                               ## Abbrev [9] 0xb6:0x51 DW_TAG_subprogram
	.quad	Lfunc_begin1                    ## DW_AT_low_pc
	.quad	Lfunc_end1                      ## DW_AT_high_pc
	.byte	1                               ## DW_AT_frame_base
	.byte	86
	.long	153                             ## DW_AT_MIPS_linkage_name
	.long	144                             ## DW_AT_name
	.byte	1                               ## DW_AT_decl_file
	.byte	12                              ## DW_AT_decl_line
	.long	269                             ## DW_AT_type
	.byte	1                               ## DW_AT_external
	.byte	1                               ## DW_AT_APPLE_optimized
	.byte	11                              ## Abbrev [11] 0xd9:0xf DW_TAG_formal_parameter
.set Lset67, Ldebug_loc0-Lsection_debug_loc ## DW_AT_location
	.long	Lset67
	.long	186                             ## DW_AT_name
	.byte	1                               ## DW_AT_decl_file
	.byte	12                              ## DW_AT_decl_line
	.long	269                             ## DW_AT_type
	.byte	11                              ## Abbrev [11] 0xe8:0xf DW_TAG_formal_parameter
.set Lset68, Ldebug_loc1-Lsection_debug_loc ## DW_AT_location
	.long	Lset68
	.long	189                             ## DW_AT_name
	.byte	1                               ## DW_AT_decl_file
	.byte	12                              ## DW_AT_decl_line
	.long	269                             ## DW_AT_type
	.byte	11                              ## Abbrev [11] 0xf7:0xf DW_TAG_formal_parameter
.set Lset69, Ldebug_loc2-Lsection_debug_loc ## DW_AT_location
	.long	Lset69
	.long	191                             ## DW_AT_name
	.byte	1                               ## DW_AT_decl_file
	.byte	12                              ## DW_AT_decl_line
	.long	269                             ## DW_AT_type
	.byte	0                               ## End Of Children Mark
	.byte	0                               ## End Of Children Mark
	.byte	12                              ## Abbrev [12] 0x108:0x5 DW_TAG_pointer_type
	.long	80                              ## DW_AT_type
	.byte	6                               ## Abbrev [6] 0x10d:0x7 DW_TAG_base_type
	.long	180                             ## DW_AT_name
	.byte	5                               ## DW_AT_encoding
	.byte	4                               ## DW_AT_byte_size
	.byte	0                               ## End Of Children Mark
Ldebug_info_end0:
	.section	__DWARF,__debug_str,regular,debug
Linfo_string:
	.asciz	"Ubuntu clang version 18.1.3 (1ubuntu1)" ## string offset=0
	.asciz	"tests/fixtures/sources/macho_switch.cpp" ## string offset=39
	.asciz	"/"                             ## string offset=79
	.asciz	"."                             ## string offset=81
	.asciz	"char"                          ## string offset=83
	.asciz	"__ARRAY_SIZE_TYPE__"           ## string offset=88
	.asciz	"vice_demo"                     ## string offset=108
	.asciz	"name"                          ## string offset=118
	.asciz	"_ZN9vice_demo4nameEi"          ## string offset=123
	.asciz	"dispatch"                      ## string offset=144
	.asciz	"_ZN9vice_demo8dispatchEiii"    ## string offset=153
	.asciz	"int"                           ## string offset=180
	.asciz	"i"                             ## string offset=184
	.asciz	"op"                            ## string offset=186
	.asciz	"a"                             ## string offset=189
	.asciz	"b"                             ## string offset=191
	.section	__DWARF,__apple_names,regular,debug
Lnames_begin:
	.long	1212240712                      ## Header Magic
	.short	1                               ## Header Version
	.short	0                               ## Header Hash Function
	.long	4                               ## Header Bucket Count
	.long	4                               ## Header Hash Count
	.long	12                              ## Header Data Length
	.long	0                               ## HeaderData Die Offset Base
	.long	1                               ## HeaderData Atom Count
	.short	1                               ## DW_ATOM_die_offset
	.short	6                               ## DW_FORM_data4
	.long	0                               ## Bucket 0
	.long	1                               ## Bucket 1
	.long	2                               ## Bucket 2
	.long	3                               ## Bucket 3
	.long	-902229704                      ## Hash in Bucket 0
	.long	1819312437                      ## Hash in Bucket 1
	.long	2090536006                      ## Hash in Bucket 2
	.long	876581011                       ## Hash in Bucket 3
.set Lset70, LNames3-Lnames_begin       ## Offset in Bucket 0
	.long	Lset70
.set Lset71, LNames2-Lnames_begin       ## Offset in Bucket 1
	.long	Lset71
.set Lset72, LNames0-Lnames_begin       ## Offset in Bucket 2
	.long	Lset72
.set Lset73, LNames1-Lnames_begin       ## Offset in Bucket 3
	.long	Lset73
LNames3:
	.long	153                             ## _ZN9vice_demo8dispatchEiii
	.long	1                               ## Num DIEs
	.long	182
	.long	0
LNames2:
	.long	144                             ## dispatch
	.long	1                               ## Num DIEs
	.long	182
	.long	0
LNames0:
	.long	118                             ## name
	.long	1                               ## Num DIEs
	.long	133
	.long	0
LNames1:
	.long	123                             ## _ZN9vice_demo4nameEi
	.long	1                               ## Num DIEs
	.long	133
	.long	0
	.section	__DWARF,__apple_objc,regular,debug
Lobjc_begin:
	.long	1212240712                      ## Header Magic
	.short	1                               ## Header Version
	.short	0                               ## Header Hash Function
	.long	1                               ## Header Bucket Count
	.long	0                               ## Header Hash Count
	.long	12                              ## Header Data Length
	.long	0                               ## HeaderData Die Offset Base
	.long	1                               ## HeaderData Atom Count
	.short	1                               ## DW_ATOM_die_offset
	.short	6                               ## DW_FORM_data4
	.long	-1                              ## Bucket 0
	.section	__DWARF,__apple_namespac,regular,debug
Lnamespac_begin:
	.long	1212240712                      ## Header Magic
	.short	1                               ## Header Version
	.short	0                               ## Header Hash Function
	.long	1                               ## Header Bucket Count
	.long	1                               ## Header Hash Count
	.long	12                              ## Header Data Length
	.long	0                               ## HeaderData Die Offset Base
	.long	1                               ## HeaderData Atom Count
	.short	1                               ## DW_ATOM_die_offset
	.short	6                               ## DW_FORM_data4
	.long	0                               ## Bucket 0
	.long	1103569264                      ## Hash in Bucket 0
.set Lset74, Lnamespac0-Lnamespac_begin ## Offset in Bucket 0
	.long	Lset74
Lnamespac0:
	.long	108                             ## vice_demo
	.long	1                               ## Num DIEs
	.long	128
	.long	0
	.section	__DWARF,__apple_types,regular,debug
Ltypes_begin:
	.long	1212240712                      ## Header Magic
	.short	1                               ## Header Version
	.short	0                               ## Header Hash Function
	.long	3                               ## Header Bucket Count
	.long	3                               ## Header Hash Count
	.long	20                              ## Header Data Length
	.long	0                               ## HeaderData Die Offset Base
	.long	3                               ## HeaderData Atom Count
	.short	1                               ## DW_ATOM_die_offset
	.short	6                               ## DW_FORM_data4
	.short	3                               ## DW_ATOM_die_tag
	.short	5                               ## DW_FORM_data2
	.short	4                               ## DW_ATOM_type_flags
	.short	11                              ## DW_FORM_data1
	.long	-1                              ## Bucket 0
	.long	-1                              ## Bucket 1
	.long	0                               ## Bucket 2
	.long	193495088                       ## Hash in Bucket 2
	.long	2090147939                      ## Hash in Bucket 2
	.long	-594775205                      ## Hash in Bucket 2
.set Lset75, Ltypes2-Ltypes_begin       ## Offset in Bucket 2
	.long	Lset75
.set Lset76, Ltypes0-Ltypes_begin       ## Offset in Bucket 2
	.long	Lset76
.set Lset77, Ltypes1-Ltypes_begin       ## Offset in Bucket 2
	.long	Lset77
Ltypes2:
	.long	180                             ## int
	.long	1                               ## Num DIEs
	.long	269
	.short	36
	.byte	0
	.long	0
Ltypes0:
	.long	83                              ## char
	.long	1                               ## Num DIEs
	.long	85
	.short	36
	.byte	0
	.long	0
Ltypes1:
	.long	88                              ## __ARRAY_SIZE_TYPE__
	.long	1                               ## Num DIEs
	.long	92
	.short	36
	.byte	0
	.long	0
.subsections_via_symbols
	.section	__DWARF,__debug_line,regular,debug
Lsection_line:
Lline_table_start0:
