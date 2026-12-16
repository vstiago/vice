	.section	__TEXT,__text,regular,pure_instructions
	.build_version macos, 11, 0
	.file	1 "." "tests/fixtures/sources/macho_switch.cpp"
	.globl	__ZN9vice_demo4nameEi           ; -- Begin function _ZN9vice_demo4nameEi
	.p2align	2
__ZN9vice_demo4nameEi:                  ; @_ZN9vice_demo4nameEi
Lfunc_begin0:
	.loc	1 5 0                           ; tests/fixtures/sources/macho_switch.cpp:5:0
	.cfi_startproc
; %bb.0:
	;DEBUG_VALUE: name:i <- $w0
	.loc	1 0 0 is_stmt 0                 ; tests/fixtures/sources/macho_switch.cpp:0:0
Lloh0:
	adrp	x8, l_.str.1@PAGE
Lloh1:
	add	x8, x8, l_.str.1@PAGEOFF
Lloh2:
	adrp	x9, l_.str@PAGE
Lloh3:
	add	x9, x9, l_.str@PAGEOFF
	cmp	w0, #0
	csel	x0, x9, x8, gt
Ltmp0:
	;DEBUG_VALUE: name:i <- [DW_OP_LLVM_entry_value 1] $w0
	.loc	1 10 1 prologue_end is_stmt 1   ; tests/fixtures/sources/macho_switch.cpp:10:1
	ret
Ltmp1:
	.loh AdrpAdd	Lloh2, Lloh3
	.loh AdrpAdd	Lloh0, Lloh1
Lfunc_end0:
	.cfi_endproc
                                        ; -- End function
	.globl	__ZN9vice_demo8dispatchEiii     ; -- Begin function _ZN9vice_demo8dispatchEiii
	.p2align	2
__ZN9vice_demo8dispatchEiii:            ; @_ZN9vice_demo8dispatchEiii
Lfunc_begin1:
	.loc	1 12 0                          ; tests/fixtures/sources/macho_switch.cpp:12:0
	.cfi_startproc
; %bb.0:
	;DEBUG_VALUE: dispatch:op <- $w0
	;DEBUG_VALUE: dispatch:a <- $w1
	;DEBUG_VALUE: dispatch:b <- $w2
	stp	x29, x30, [sp, #-16]!           ; 16-byte Folded Spill
	mov	x29, sp
	.cfi_def_cfa w29, 16
	.cfi_offset w30, -8
	.cfi_offset w29, -16
	mov	x8, x0
Ltmp2:
	;DEBUG_VALUE: dispatch:op <- $w8
	mov	w0, #0                          ; =0x0
Ltmp3:
	.loc	1 13 5 prologue_end             ; tests/fixtures/sources/macho_switch.cpp:13:5
	cmp	w8, #1
	b.le	LBB1_5
Ltmp4:
; %bb.1:
	;DEBUG_VALUE: dispatch:op <- $w8
	;DEBUG_VALUE: dispatch:b <- $w2
	;DEBUG_VALUE: dispatch:a <- $w1
	cmp	w8, #2
	b.eq	LBB1_8
Ltmp5:
; %bb.2:
	;DEBUG_VALUE: dispatch:op <- $w8
	;DEBUG_VALUE: dispatch:b <- $w2
	;DEBUG_VALUE: dispatch:a <- $w1
	cmp	w8, #3
	b.eq	LBB1_9
Ltmp6:
; %bb.3:
	;DEBUG_VALUE: dispatch:op <- $w8
	;DEBUG_VALUE: dispatch:b <- $w2
	;DEBUG_VALUE: dispatch:a <- $w1
	cmp	w8, #4
	b.ne	LBB1_10
Ltmp7:
; %bb.4:
	;DEBUG_VALUE: dispatch:op <- $w8
	;DEBUG_VALUE: dispatch:b <- $w2
	;DEBUG_VALUE: dispatch:a <- $w1
	.loc	1 18 31                         ; tests/fixtures/sources/macho_switch.cpp:18:31
	eor	w0, w2, w1
	.loc	1 18 20 is_stmt 0               ; tests/fixtures/sources/macho_switch.cpp:18:20
	bl	_vice_ext
Ltmp8:
	;DEBUG_VALUE: dispatch:b <- [DW_OP_LLVM_entry_value 1] $w2
	;DEBUG_VALUE: dispatch:a <- [DW_OP_LLVM_entry_value 1] $w1
	.loc	1 18 36                         ; tests/fixtures/sources/macho_switch.cpp:18:36
	lsl	w0, w0, #2
Ltmp9:
	.loc	1 21 1 epilogue_begin is_stmt 1 ; tests/fixtures/sources/macho_switch.cpp:21:1
	ldp	x29, x30, [sp], #16             ; 16-byte Folded Reload
	ret
Ltmp10:
LBB1_5:
	;DEBUG_VALUE: dispatch:op <- $w8
	;DEBUG_VALUE: dispatch:b <- $w2
	;DEBUG_VALUE: dispatch:a <- $w1
	.loc	1 13 5                          ; tests/fixtures/sources/macho_switch.cpp:13:5
	cbz	w8, LBB1_11
Ltmp11:
; %bb.6:
	;DEBUG_VALUE: dispatch:op <- $w8
	;DEBUG_VALUE: dispatch:b <- $w2
	;DEBUG_VALUE: dispatch:a <- $w1
	cmp	w8, #1
	b.ne	LBB1_10
Ltmp12:
; %bb.7:
	;DEBUG_VALUE: dispatch:op <- $w8
	;DEBUG_VALUE: dispatch:b <- $w2
	;DEBUG_VALUE: dispatch:a <- $w1
	.loc	1 15 31                         ; tests/fixtures/sources/macho_switch.cpp:15:31
	sub	w0, w1, w2
	.loc	1 15 20 is_stmt 0               ; tests/fixtures/sources/macho_switch.cpp:15:20
	bl	_vice_ext
Ltmp13:
	;DEBUG_VALUE: dispatch:b <- [DW_OP_LLVM_entry_value 1] $w2
	;DEBUG_VALUE: dispatch:a <- [DW_OP_LLVM_entry_value 1] $w1
	.loc	1 15 36                         ; tests/fixtures/sources/macho_switch.cpp:15:36
	add	w0, w0, w0, lsl #1
Ltmp14:
	.loc	1 21 1 epilogue_begin is_stmt 1 ; tests/fixtures/sources/macho_switch.cpp:21:1
	ldp	x29, x30, [sp], #16             ; 16-byte Folded Reload
	ret
Ltmp15:
LBB1_8:
	;DEBUG_VALUE: dispatch:op <- $w8
	;DEBUG_VALUE: dispatch:b <- $w2
	;DEBUG_VALUE: dispatch:a <- $w1
	.loc	1 16 31                         ; tests/fixtures/sources/macho_switch.cpp:16:31
	mul	w0, w2, w1
	.loc	1 16 20 is_stmt 0               ; tests/fixtures/sources/macho_switch.cpp:16:20
	bl	_vice_ext
Ltmp16:
	;DEBUG_VALUE: dispatch:b <- [DW_OP_LLVM_entry_value 1] $w2
	;DEBUG_VALUE: dispatch:a <- [DW_OP_LLVM_entry_value 1] $w1
	.loc	1 16 36                         ; tests/fixtures/sources/macho_switch.cpp:16:36
	add	w0, w0, #7
Ltmp17:
	.loc	1 21 1 epilogue_begin is_stmt 1 ; tests/fixtures/sources/macho_switch.cpp:21:1
	ldp	x29, x30, [sp], #16             ; 16-byte Folded Reload
	ret
Ltmp18:
LBB1_9:
	;DEBUG_VALUE: dispatch:op <- $w8
	;DEBUG_VALUE: dispatch:b <- $w2
	;DEBUG_VALUE: dispatch:a <- $w1
	.loc	1 17 31                         ; tests/fixtures/sources/macho_switch.cpp:17:31
	sdiv	w0, w1, w2
	.loc	1 17 20 is_stmt 0               ; tests/fixtures/sources/macho_switch.cpp:17:20
	bl	_vice_ext
Ltmp19:
	;DEBUG_VALUE: dispatch:b <- [DW_OP_LLVM_entry_value 1] $w2
	;DEBUG_VALUE: dispatch:a <- [DW_OP_LLVM_entry_value 1] $w1
	.loc	1 17 36                         ; tests/fixtures/sources/macho_switch.cpp:17:36
	sub	w0, w0, #1
Ltmp20:
LBB1_10:
	.loc	1 21 1 epilogue_begin is_stmt 1 ; tests/fixtures/sources/macho_switch.cpp:21:1
	ldp	x29, x30, [sp], #16             ; 16-byte Folded Reload
	ret
LBB1_11:
Ltmp21:
	;DEBUG_VALUE: dispatch:op <- $w8
	;DEBUG_VALUE: dispatch:b <- $w2
	;DEBUG_VALUE: dispatch:a <- $w1
	.loc	1 14 31                         ; tests/fixtures/sources/macho_switch.cpp:14:31
	add	w0, w2, w1
	.loc	1 14 20 epilogue_begin is_stmt 0 ; tests/fixtures/sources/macho_switch.cpp:14:20
	ldp	x29, x30, [sp], #16             ; 16-byte Folded Reload
Ltmp22:
	b	_vice_ext
Ltmp23:
Lfunc_end1:
	.cfi_endproc
                                        ; -- End function
	.section	__TEXT,__cstring,cstring_literals
l_.str:                                 ; @.str
	.asciz	"positive"

l_.str.1:                               ; @.str.1
	.asciz	"non-positive"

	.section	__DWARF,__debug_loc,regular,debug
Lsection_debug_loc:
Ldebug_loc0:
.set Lset0, Lfunc_begin0-Lfunc_begin0
	.quad	Lset0
.set Lset1, Ltmp0-Lfunc_begin0
	.quad	Lset1
	.short	1                               ; Loc expr size
	.byte	80                              ; DW_OP_reg0
.set Lset2, Ltmp0-Lfunc_begin0
	.quad	Lset2
.set Lset3, Lfunc_end0-Lfunc_begin0
	.quad	Lset3
	.short	4                               ; Loc expr size
	.byte	163                             ; DW_OP_entry_value
	.byte	1                               ; 1
	.byte	80                              ; DW_OP_reg0
	.byte	159                             ; DW_OP_stack_value
	.quad	0
	.quad	0
Ldebug_loc1:
.set Lset4, Lfunc_begin1-Lfunc_begin0
	.quad	Lset4
.set Lset5, Ltmp2-Lfunc_begin0
	.quad	Lset5
	.short	1                               ; Loc expr size
	.byte	80                              ; DW_OP_reg0
.set Lset6, Ltmp2-Lfunc_begin0
	.quad	Lset6
.set Lset7, Ltmp8-Lfunc_begin0
	.quad	Lset7
	.short	1                               ; Loc expr size
	.byte	88                              ; DW_OP_reg8
.set Lset8, Ltmp10-Lfunc_begin0
	.quad	Lset8
.set Lset9, Ltmp13-Lfunc_begin0
	.quad	Lset9
	.short	1                               ; Loc expr size
	.byte	88                              ; DW_OP_reg8
.set Lset10, Ltmp15-Lfunc_begin0
	.quad	Lset10
.set Lset11, Ltmp16-Lfunc_begin0
	.quad	Lset11
	.short	1                               ; Loc expr size
	.byte	88                              ; DW_OP_reg8
.set Lset12, Ltmp18-Lfunc_begin0
	.quad	Lset12
.set Lset13, Ltmp19-Lfunc_begin0
	.quad	Lset13
	.short	1                               ; Loc expr size
	.byte	88                              ; DW_OP_reg8
.set Lset14, Ltmp21-Lfunc_begin0
	.quad	Lset14
.set Lset15, Ltmp23-Lfunc_begin0
	.quad	Lset15
	.short	1                               ; Loc expr size
	.byte	88                              ; DW_OP_reg8
	.quad	0
	.quad	0
Ldebug_loc2:
.set Lset16, Lfunc_begin1-Lfunc_begin0
	.quad	Lset16
.set Lset17, Ltmp8-Lfunc_begin0
	.quad	Lset17
	.short	1                               ; Loc expr size
	.byte	81                              ; DW_OP_reg1
.set Lset18, Ltmp8-Lfunc_begin0
	.quad	Lset18
.set Lset19, Ltmp10-Lfunc_begin0
	.quad	Lset19
	.short	4                               ; Loc expr size
	.byte	163                             ; DW_OP_entry_value
	.byte	1                               ; 1
	.byte	81                              ; DW_OP_reg1
	.byte	159                             ; DW_OP_stack_value
.set Lset20, Ltmp10-Lfunc_begin0
	.quad	Lset20
.set Lset21, Ltmp13-Lfunc_begin0
	.quad	Lset21
	.short	1                               ; Loc expr size
	.byte	81                              ; DW_OP_reg1
.set Lset22, Ltmp13-Lfunc_begin0
	.quad	Lset22
.set Lset23, Ltmp15-Lfunc_begin0
	.quad	Lset23
	.short	4                               ; Loc expr size
	.byte	163                             ; DW_OP_entry_value
	.byte	1                               ; 1
	.byte	81                              ; DW_OP_reg1
	.byte	159                             ; DW_OP_stack_value
.set Lset24, Ltmp15-Lfunc_begin0
	.quad	Lset24
.set Lset25, Ltmp16-Lfunc_begin0
	.quad	Lset25
	.short	1                               ; Loc expr size
	.byte	81                              ; DW_OP_reg1
.set Lset26, Ltmp16-Lfunc_begin0
	.quad	Lset26
.set Lset27, Ltmp18-Lfunc_begin0
	.quad	Lset27
	.short	4                               ; Loc expr size
	.byte	163                             ; DW_OP_entry_value
	.byte	1                               ; 1
	.byte	81                              ; DW_OP_reg1
	.byte	159                             ; DW_OP_stack_value
.set Lset28, Ltmp18-Lfunc_begin0
	.quad	Lset28
.set Lset29, Ltmp19-Lfunc_begin0
	.quad	Lset29
	.short	1                               ; Loc expr size
	.byte	81                              ; DW_OP_reg1
.set Lset30, Ltmp19-Lfunc_begin0
	.quad	Lset30
.set Lset31, Ltmp20-Lfunc_begin0
	.quad	Lset31
	.short	4                               ; Loc expr size
	.byte	163                             ; DW_OP_entry_value
	.byte	1                               ; 1
	.byte	81                              ; DW_OP_reg1
	.byte	159                             ; DW_OP_stack_value
.set Lset32, Ltmp21-Lfunc_begin0
	.quad	Lset32
.set Lset33, Ltmp23-Lfunc_begin0
	.quad	Lset33
	.short	1                               ; Loc expr size
	.byte	81                              ; DW_OP_reg1
	.quad	0
	.quad	0
Ldebug_loc3:
.set Lset34, Lfunc_begin1-Lfunc_begin0
	.quad	Lset34
.set Lset35, Ltmp8-Lfunc_begin0
	.quad	Lset35
	.short	1                               ; Loc expr size
	.byte	82                              ; DW_OP_reg2
.set Lset36, Ltmp8-Lfunc_begin0
	.quad	Lset36
.set Lset37, Ltmp10-Lfunc_begin0
	.quad	Lset37
	.short	4                               ; Loc expr size
	.byte	163                             ; DW_OP_entry_value
	.byte	1                               ; 1
	.byte	82                              ; DW_OP_reg2
	.byte	159                             ; DW_OP_stack_value
.set Lset38, Ltmp10-Lfunc_begin0
	.quad	Lset38
.set Lset39, Ltmp13-Lfunc_begin0
	.quad	Lset39
	.short	1                               ; Loc expr size
	.byte	82                              ; DW_OP_reg2
.set Lset40, Ltmp13-Lfunc_begin0
	.quad	Lset40
.set Lset41, Ltmp15-Lfunc_begin0
	.quad	Lset41
	.short	4                               ; Loc expr size
	.byte	163                             ; DW_OP_entry_value
	.byte	1                               ; 1
	.byte	82                              ; DW_OP_reg2
	.byte	159                             ; DW_OP_stack_value
.set Lset42, Ltmp15-Lfunc_begin0
	.quad	Lset42
.set Lset43, Ltmp16-Lfunc_begin0
	.quad	Lset43
	.short	1                               ; Loc expr size
	.byte	82                              ; DW_OP_reg2
.set Lset44, Ltmp16-Lfunc_begin0
	.quad	Lset44
.set Lset45, Ltmp18-Lfunc_begin0
	.quad	Lset45
	.short	4                               ; Loc expr size
	.byte	163                             ; DW_OP_entry_value
	.byte	1                               ; 1
	.byte	82                              ; DW_OP_reg2
	.byte	159                             ; DW_OP_stack_value
.set Lset46, Ltmp18-Lfunc_begin0
	.quad	Lset46
.set Lset47, Ltmp19-Lfunc_begin0
	.quad	Lset47
	.short	1                               ; Loc expr size
	.byte	82                              ; DW_OP_reg2
.set Lset48, Ltmp19-Lfunc_begin0
	.quad	Lset48
.set Lset49, Ltmp20-Lfunc_begin0
	.quad	Lset49
	.short	4                               ; Loc expr size
	.byte	163                             ; DW_OP_entry_value
	.byte	1                               ; 1
	.byte	82                              ; DW_OP_reg2
	.byte	159                             ; DW_OP_stack_value
.set Lset50, Ltmp21-Lfunc_begin0
	.quad	Lset50
.set Lset51, Ltmp23-Lfunc_begin0
	.quad	Lset51
	.short	1                               ; Loc expr size
	.byte	82                              ; DW_OP_reg2
	.quad	0
	.quad	0
	.section	__DWARF,__debug_abbrev,regular,debug
Lsection_abbrev:
	.byte	1                               ; Abbreviation Code
	.byte	17                              ; DW_TAG_compile_unit
	.byte	1                               ; DW_CHILDREN_yes
	.byte	37                              ; DW_AT_producer
	.byte	14                              ; DW_FORM_strp
	.byte	19                              ; DW_AT_language
	.byte	5                               ; DW_FORM_data2
	.byte	3                               ; DW_AT_name
	.byte	14                              ; DW_FORM_strp
	.ascii	"\202|"                         ; DW_AT_LLVM_sysroot
	.byte	14                              ; DW_FORM_strp
	.byte	16                              ; DW_AT_stmt_list
	.byte	23                              ; DW_FORM_sec_offset
	.byte	27                              ; DW_AT_comp_dir
	.byte	14                              ; DW_FORM_strp
	.ascii	"\341\177"                      ; DW_AT_APPLE_optimized
	.byte	25                              ; DW_FORM_flag_present
	.byte	17                              ; DW_AT_low_pc
	.byte	1                               ; DW_FORM_addr
	.byte	18                              ; DW_AT_high_pc
	.byte	6                               ; DW_FORM_data4
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	2                               ; Abbreviation Code
	.byte	52                              ; DW_TAG_variable
	.byte	0                               ; DW_CHILDREN_no
	.byte	73                              ; DW_AT_type
	.byte	19                              ; DW_FORM_ref4
	.byte	58                              ; DW_AT_decl_file
	.byte	11                              ; DW_FORM_data1
	.byte	59                              ; DW_AT_decl_line
	.byte	11                              ; DW_FORM_data1
	.byte	2                               ; DW_AT_location
	.byte	24                              ; DW_FORM_exprloc
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	3                               ; Abbreviation Code
	.byte	1                               ; DW_TAG_array_type
	.byte	1                               ; DW_CHILDREN_yes
	.byte	73                              ; DW_AT_type
	.byte	19                              ; DW_FORM_ref4
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	4                               ; Abbreviation Code
	.byte	33                              ; DW_TAG_subrange_type
	.byte	0                               ; DW_CHILDREN_no
	.byte	73                              ; DW_AT_type
	.byte	19                              ; DW_FORM_ref4
	.byte	55                              ; DW_AT_count
	.byte	11                              ; DW_FORM_data1
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	5                               ; Abbreviation Code
	.byte	38                              ; DW_TAG_const_type
	.byte	0                               ; DW_CHILDREN_no
	.byte	73                              ; DW_AT_type
	.byte	19                              ; DW_FORM_ref4
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	6                               ; Abbreviation Code
	.byte	36                              ; DW_TAG_base_type
	.byte	0                               ; DW_CHILDREN_no
	.byte	3                               ; DW_AT_name
	.byte	14                              ; DW_FORM_strp
	.byte	62                              ; DW_AT_encoding
	.byte	11                              ; DW_FORM_data1
	.byte	11                              ; DW_AT_byte_size
	.byte	11                              ; DW_FORM_data1
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	7                               ; Abbreviation Code
	.byte	36                              ; DW_TAG_base_type
	.byte	0                               ; DW_CHILDREN_no
	.byte	3                               ; DW_AT_name
	.byte	14                              ; DW_FORM_strp
	.byte	11                              ; DW_AT_byte_size
	.byte	11                              ; DW_FORM_data1
	.byte	62                              ; DW_AT_encoding
	.byte	11                              ; DW_FORM_data1
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	8                               ; Abbreviation Code
	.byte	57                              ; DW_TAG_namespace
	.byte	1                               ; DW_CHILDREN_yes
	.byte	3                               ; DW_AT_name
	.byte	14                              ; DW_FORM_strp
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	9                               ; Abbreviation Code
	.byte	46                              ; DW_TAG_subprogram
	.byte	1                               ; DW_CHILDREN_yes
	.byte	17                              ; DW_AT_low_pc
	.byte	1                               ; DW_FORM_addr
	.byte	18                              ; DW_AT_high_pc
	.byte	6                               ; DW_FORM_data4
	.ascii	"\347\177"                      ; DW_AT_APPLE_omit_frame_ptr
	.byte	25                              ; DW_FORM_flag_present
	.byte	64                              ; DW_AT_frame_base
	.byte	24                              ; DW_FORM_exprloc
	.byte	122                             ; DW_AT_call_all_calls
	.byte	25                              ; DW_FORM_flag_present
	.byte	110                             ; DW_AT_linkage_name
	.byte	14                              ; DW_FORM_strp
	.byte	3                               ; DW_AT_name
	.byte	14                              ; DW_FORM_strp
	.byte	58                              ; DW_AT_decl_file
	.byte	11                              ; DW_FORM_data1
	.byte	59                              ; DW_AT_decl_line
	.byte	11                              ; DW_FORM_data1
	.byte	73                              ; DW_AT_type
	.byte	19                              ; DW_FORM_ref4
	.byte	63                              ; DW_AT_external
	.byte	25                              ; DW_FORM_flag_present
	.ascii	"\341\177"                      ; DW_AT_APPLE_optimized
	.byte	25                              ; DW_FORM_flag_present
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	10                              ; Abbreviation Code
	.byte	5                               ; DW_TAG_formal_parameter
	.byte	0                               ; DW_CHILDREN_no
	.byte	2                               ; DW_AT_location
	.byte	23                              ; DW_FORM_sec_offset
	.byte	3                               ; DW_AT_name
	.byte	14                              ; DW_FORM_strp
	.byte	58                              ; DW_AT_decl_file
	.byte	11                              ; DW_FORM_data1
	.byte	59                              ; DW_AT_decl_line
	.byte	11                              ; DW_FORM_data1
	.byte	73                              ; DW_AT_type
	.byte	19                              ; DW_FORM_ref4
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	11                              ; Abbreviation Code
	.byte	46                              ; DW_TAG_subprogram
	.byte	1                               ; DW_CHILDREN_yes
	.byte	17                              ; DW_AT_low_pc
	.byte	1                               ; DW_FORM_addr
	.byte	18                              ; DW_AT_high_pc
	.byte	6                               ; DW_FORM_data4
	.byte	64                              ; DW_AT_frame_base
	.byte	24                              ; DW_FORM_exprloc
	.byte	122                             ; DW_AT_call_all_calls
	.byte	25                              ; DW_FORM_flag_present
	.byte	110                             ; DW_AT_linkage_name
	.byte	14                              ; DW_FORM_strp
	.byte	3                               ; DW_AT_name
	.byte	14                              ; DW_FORM_strp
	.byte	58                              ; DW_AT_decl_file
	.byte	11                              ; DW_FORM_data1
	.byte	59                              ; DW_AT_decl_line
	.byte	11                              ; DW_FORM_data1
	.byte	73                              ; DW_AT_type
	.byte	19                              ; DW_FORM_ref4
	.byte	63                              ; DW_AT_external
	.byte	25                              ; DW_FORM_flag_present
	.ascii	"\341\177"                      ; DW_AT_APPLE_optimized
	.byte	25                              ; DW_FORM_flag_present
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	12                              ; Abbreviation Code
	.byte	72                              ; DW_TAG_call_site
	.byte	0                               ; DW_CHILDREN_no
	.byte	127                             ; DW_AT_call_origin
	.byte	19                              ; DW_FORM_ref4
	.byte	125                             ; DW_AT_call_return_pc
	.byte	1                               ; DW_FORM_addr
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	13                              ; Abbreviation Code
	.byte	72                              ; DW_TAG_call_site
	.byte	0                               ; DW_CHILDREN_no
	.byte	127                             ; DW_AT_call_origin
	.byte	19                              ; DW_FORM_ref4
	.ascii	"\202\001"                      ; DW_AT_call_tail_call
	.byte	25                              ; DW_FORM_flag_present
	.ascii	"\201\001"                      ; DW_AT_call_pc
	.byte	1                               ; DW_FORM_addr
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	14                              ; Abbreviation Code
	.byte	46                              ; DW_TAG_subprogram
	.byte	1                               ; DW_CHILDREN_yes
	.byte	3                               ; DW_AT_name
	.byte	14                              ; DW_FORM_strp
	.byte	58                              ; DW_AT_decl_file
	.byte	11                              ; DW_FORM_data1
	.byte	59                              ; DW_AT_decl_line
	.byte	11                              ; DW_FORM_data1
	.byte	73                              ; DW_AT_type
	.byte	19                              ; DW_FORM_ref4
	.byte	60                              ; DW_AT_declaration
	.byte	25                              ; DW_FORM_flag_present
	.byte	63                              ; DW_AT_external
	.byte	25                              ; DW_FORM_flag_present
	.ascii	"\341\177"                      ; DW_AT_APPLE_optimized
	.byte	25                              ; DW_FORM_flag_present
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	15                              ; Abbreviation Code
	.byte	5                               ; DW_TAG_formal_parameter
	.byte	0                               ; DW_CHILDREN_no
	.byte	73                              ; DW_AT_type
	.byte	19                              ; DW_FORM_ref4
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	16                              ; Abbreviation Code
	.byte	15                              ; DW_TAG_pointer_type
	.byte	0                               ; DW_CHILDREN_no
	.byte	73                              ; DW_AT_type
	.byte	19                              ; DW_FORM_ref4
	.byte	0                               ; EOM(1)
	.byte	0                               ; EOM(2)
	.byte	0                               ; EOM(3)
	.section	__DWARF,__debug_info,regular,debug
Lsection_info:
Lcu_begin0:
.set Lset52, Ldebug_info_end0-Ldebug_info_start0 ; Length of Unit
	.long	Lset52
Ldebug_info_start0:
	.short	4                               ; DWARF version number
.set Lset53, Lsection_abbrev-Lsection_abbrev ; Offset Into Abbrev. Section
	.long	Lset53
	.byte	8                               ; Address Size (in bytes)
	.byte	1                               ; Abbrev [1] 0xb:0x14d DW_TAG_compile_unit
	.long	0                               ; DW_AT_producer
	.short	33                              ; DW_AT_language
	.long	39                              ; DW_AT_name
	.long	79                              ; DW_AT_LLVM_sysroot
.set Lset54, Lline_table_start0-Lsection_line ; DW_AT_stmt_list
	.long	Lset54
	.long	81                              ; DW_AT_comp_dir
                                        ; DW_AT_APPLE_optimized
	.quad	Lfunc_begin0                    ; DW_AT_low_pc
.set Lset55, Lfunc_end1-Lfunc_begin0    ; DW_AT_high_pc
	.long	Lset55
	.byte	2                               ; Abbrev [2] 0x2e:0x11 DW_TAG_variable
	.long	63                              ; DW_AT_type
	.byte	1                               ; DW_AT_decl_file
	.byte	7                               ; DW_AT_decl_line
	.byte	9                               ; DW_AT_location
	.byte	3
	.quad	l_.str
	.byte	3                               ; Abbrev [3] 0x3f:0xc DW_TAG_array_type
	.long	75                              ; DW_AT_type
	.byte	4                               ; Abbrev [4] 0x44:0x6 DW_TAG_subrange_type
	.long	87                              ; DW_AT_type
	.byte	9                               ; DW_AT_count
	.byte	0                               ; End Of Children Mark
	.byte	5                               ; Abbrev [5] 0x4b:0x5 DW_TAG_const_type
	.long	80                              ; DW_AT_type
	.byte	6                               ; Abbrev [6] 0x50:0x7 DW_TAG_base_type
	.long	83                              ; DW_AT_name
	.byte	6                               ; DW_AT_encoding
	.byte	1                               ; DW_AT_byte_size
	.byte	7                               ; Abbrev [7] 0x57:0x7 DW_TAG_base_type
	.long	88                              ; DW_AT_name
	.byte	8                               ; DW_AT_byte_size
	.byte	7                               ; DW_AT_encoding
	.byte	2                               ; Abbrev [2] 0x5e:0x11 DW_TAG_variable
	.long	111                             ; DW_AT_type
	.byte	1                               ; DW_AT_decl_file
	.byte	9                               ; DW_AT_decl_line
	.byte	9                               ; DW_AT_location
	.byte	3
	.quad	l_.str.1
	.byte	3                               ; Abbrev [3] 0x6f:0xc DW_TAG_array_type
	.long	75                              ; DW_AT_type
	.byte	4                               ; Abbrev [4] 0x74:0x6 DW_TAG_subrange_type
	.long	87                              ; DW_AT_type
	.byte	13                              ; DW_AT_count
	.byte	0                               ; End Of Children Mark
	.byte	8                               ; Abbrev [8] 0x7b:0xbf DW_TAG_namespace
	.long	108                             ; DW_AT_name
	.byte	9                               ; Abbrev [9] 0x80:0x2d DW_TAG_subprogram
	.quad	Lfunc_begin0                    ; DW_AT_low_pc
.set Lset56, Lfunc_end0-Lfunc_begin0    ; DW_AT_high_pc
	.long	Lset56
                                        ; DW_AT_APPLE_omit_frame_ptr
	.byte	1                               ; DW_AT_frame_base
	.byte	111
                                        ; DW_AT_call_all_calls
	.long	123                             ; DW_AT_linkage_name
	.long	118                             ; DW_AT_name
	.byte	1                               ; DW_AT_decl_file
	.byte	5                               ; DW_AT_decl_line
	.long	338                             ; DW_AT_type
                                        ; DW_AT_external
                                        ; DW_AT_APPLE_optimized
	.byte	10                              ; Abbrev [10] 0x9d:0xf DW_TAG_formal_parameter
.set Lset57, Ldebug_loc0-Lsection_debug_loc ; DW_AT_location
	.long	Lset57
	.long	193                             ; DW_AT_name
	.byte	1                               ; DW_AT_decl_file
	.byte	5                               ; DW_AT_decl_line
	.long	331                             ; DW_AT_type
	.byte	0                               ; End Of Children Mark
	.byte	11                              ; Abbrev [11] 0xad:0x8c DW_TAG_subprogram
	.quad	Lfunc_begin1                    ; DW_AT_low_pc
.set Lset58, Lfunc_end1-Lfunc_begin1    ; DW_AT_high_pc
	.long	Lset58
	.byte	1                               ; DW_AT_frame_base
	.byte	109
                                        ; DW_AT_call_all_calls
	.long	153                             ; DW_AT_linkage_name
	.long	144                             ; DW_AT_name
	.byte	1                               ; DW_AT_decl_file
	.byte	12                              ; DW_AT_decl_line
	.long	331                             ; DW_AT_type
                                        ; DW_AT_external
                                        ; DW_AT_APPLE_optimized
	.byte	10                              ; Abbrev [10] 0xca:0xf DW_TAG_formal_parameter
.set Lset59, Ldebug_loc1-Lsection_debug_loc ; DW_AT_location
	.long	Lset59
	.long	195                             ; DW_AT_name
	.byte	1                               ; DW_AT_decl_file
	.byte	12                              ; DW_AT_decl_line
	.long	331                             ; DW_AT_type
	.byte	10                              ; Abbrev [10] 0xd9:0xf DW_TAG_formal_parameter
.set Lset60, Ldebug_loc2-Lsection_debug_loc ; DW_AT_location
	.long	Lset60
	.long	198                             ; DW_AT_name
	.byte	1                               ; DW_AT_decl_file
	.byte	12                              ; DW_AT_decl_line
	.long	331                             ; DW_AT_type
	.byte	10                              ; Abbrev [10] 0xe8:0xf DW_TAG_formal_parameter
.set Lset61, Ldebug_loc3-Lsection_debug_loc ; DW_AT_location
	.long	Lset61
	.long	200                             ; DW_AT_name
	.byte	1                               ; DW_AT_decl_file
	.byte	12                              ; DW_AT_decl_line
	.long	331                             ; DW_AT_type
	.byte	12                              ; Abbrev [12] 0xf7:0xd DW_TAG_call_site
	.long	314                             ; DW_AT_call_origin
	.quad	Ltmp8                           ; DW_AT_call_return_pc
	.byte	12                              ; Abbrev [12] 0x104:0xd DW_TAG_call_site
	.long	314                             ; DW_AT_call_origin
	.quad	Ltmp13                          ; DW_AT_call_return_pc
	.byte	12                              ; Abbrev [12] 0x111:0xd DW_TAG_call_site
	.long	314                             ; DW_AT_call_origin
	.quad	Ltmp16                          ; DW_AT_call_return_pc
	.byte	12                              ; Abbrev [12] 0x11e:0xd DW_TAG_call_site
	.long	314                             ; DW_AT_call_origin
	.quad	Ltmp19                          ; DW_AT_call_return_pc
	.byte	13                              ; Abbrev [13] 0x12b:0xd DW_TAG_call_site
	.long	314                             ; DW_AT_call_origin
                                        ; DW_AT_call_tail_call
	.quad	Ltmp22                          ; DW_AT_call_pc
	.byte	0                               ; End Of Children Mark
	.byte	0                               ; End Of Children Mark
	.byte	14                              ; Abbrev [14] 0x13a:0x11 DW_TAG_subprogram
	.long	180                             ; DW_AT_name
	.byte	1                               ; DW_AT_decl_file
	.byte	1                               ; DW_AT_decl_line
	.long	331                             ; DW_AT_type
                                        ; DW_AT_declaration
                                        ; DW_AT_external
                                        ; DW_AT_APPLE_optimized
	.byte	15                              ; Abbrev [15] 0x145:0x5 DW_TAG_formal_parameter
	.long	331                             ; DW_AT_type
	.byte	0                               ; End Of Children Mark
	.byte	6                               ; Abbrev [6] 0x14b:0x7 DW_TAG_base_type
	.long	189                             ; DW_AT_name
	.byte	5                               ; DW_AT_encoding
	.byte	4                               ; DW_AT_byte_size
	.byte	16                              ; Abbrev [16] 0x152:0x5 DW_TAG_pointer_type
	.long	75                              ; DW_AT_type
	.byte	0                               ; End Of Children Mark
Ldebug_info_end0:
	.section	__DWARF,__debug_str,regular,debug
Linfo_string:
	.asciz	"Ubuntu clang version 18.1.3 (1ubuntu1)" ; string offset=0
	.asciz	"tests/fixtures/sources/macho_switch.cpp" ; string offset=39
	.asciz	"/"                             ; string offset=79
	.asciz	"."                             ; string offset=81
	.asciz	"char"                          ; string offset=83
	.asciz	"__ARRAY_SIZE_TYPE__"           ; string offset=88
	.asciz	"vice_demo"                     ; string offset=108
	.asciz	"name"                          ; string offset=118
	.asciz	"_ZN9vice_demo4nameEi"          ; string offset=123
	.asciz	"dispatch"                      ; string offset=144
	.asciz	"_ZN9vice_demo8dispatchEiii"    ; string offset=153
	.asciz	"vice_ext"                      ; string offset=180
	.asciz	"int"                           ; string offset=189
	.asciz	"i"                             ; string offset=193
	.asciz	"op"                            ; string offset=195
	.asciz	"a"                             ; string offset=198
	.asciz	"b"                             ; string offset=200
	.section	__DWARF,__apple_names,regular,debug
Lnames_begin:
	.long	1212240712                      ; Header Magic
	.short	1                               ; Header Version
	.short	0                               ; Header Hash Function
	.long	4                               ; Header Bucket Count
	.long	4                               ; Header Hash Count
	.long	12                              ; Header Data Length
	.long	0                               ; HeaderData Die Offset Base
	.long	1                               ; HeaderData Atom Count
	.short	1                               ; DW_ATOM_die_offset
	.short	6                               ; DW_FORM_data4
	.long	0                               ; Bucket 0
	.long	1                               ; Bucket 1
	.long	2                               ; Bucket 2
	.long	3                               ; Bucket 3
	.long	-902229704                      ; Hash in Bucket 0
	.long	1819312437                      ; Hash in Bucket 1
	.long	2090536006                      ; Hash in Bucket 2
	.long	876581011                       ; Hash in Bucket 3
.set Lset62, LNames3-Lnames_begin       ; Offset in Bucket 0
	.long	Lset62
.set Lset63, LNames2-Lnames_begin       ; Offset in Bucket 1
	.long	Lset63
.set Lset64, LNames0-Lnames_begin       ; Offset in Bucket 2
	.long	Lset64
.set Lset65, LNames1-Lnames_begin       ; Offset in Bucket 3
	.long	Lset65
LNames3:
	.long	153                             ; _ZN9vice_demo8dispatchEiii
	.long	1                               ; Num DIEs
	.long	173
	.long	0
LNames2:
	.long	144                             ; dispatch
	.long	1                               ; Num DIEs
	.long	173
	.long	0
LNames0:
	.long	118                             ; name
	.long	1                               ; Num DIEs
	.long	128
	.long	0
LNames1:
	.long	123                             ; _ZN9vice_demo4nameEi
	.long	1                               ; Num DIEs
	.long	128
	.long	0
	.section	__DWARF,__apple_objc,regular,debug
Lobjc_begin:
	.long	1212240712                      ; Header Magic
	.short	1                               ; Header Version
	.short	0                               ; Header Hash Function
	.long	1                               ; Header Bucket Count
	.long	0                               ; Header Hash Count
	.long	12                              ; Header Data Length
	.long	0                               ; HeaderData Die Offset Base
	.long	1                               ; HeaderData Atom Count
	.short	1                               ; DW_ATOM_die_offset
	.short	6                               ; DW_FORM_data4
	.long	-1                              ; Bucket 0
	.section	__DWARF,__apple_namespac,regular,debug
Lnamespac_begin:
	.long	1212240712                      ; Header Magic
	.short	1                               ; Header Version
	.short	0                               ; Header Hash Function
	.long	1                               ; Header Bucket Count
	.long	1                               ; Header Hash Count
	.long	12                              ; Header Data Length
	.long	0                               ; HeaderData Die Offset Base
	.long	1                               ; HeaderData Atom Count
	.short	1                               ; DW_ATOM_die_offset
	.short	6                               ; DW_FORM_data4
	.long	0                               ; Bucket 0
	.long	1103569264                      ; Hash in Bucket 0
.set Lset66, Lnamespac0-Lnamespac_begin ; Offset in Bucket 0
	.long	Lset66
Lnamespac0:
	.long	108                             ; vice_demo
	.long	1                               ; Num DIEs
	.long	123
	.long	0
	.section	__DWARF,__apple_types,regular,debug
Ltypes_begin:
	.long	1212240712                      ; Header Magic
	.short	1                               ; Header Version
	.short	0                               ; Header Hash Function
	.long	3                               ; Header Bucket Count
	.long	3                               ; Header Hash Count
	.long	20                              ; Header Data Length
	.long	0                               ; HeaderData Die Offset Base
	.long	3                               ; HeaderData Atom Count
	.short	1                               ; DW_ATOM_die_offset
	.short	6                               ; DW_FORM_data4
	.short	3                               ; DW_ATOM_die_tag
	.short	5                               ; DW_FORM_data2
	.short	4                               ; DW_ATOM_type_flags
	.short	11                              ; DW_FORM_data1
	.long	-1                              ; Bucket 0
	.long	-1                              ; Bucket 1
	.long	0                               ; Bucket 2
	.long	193495088                       ; Hash in Bucket 2
	.long	2090147939                      ; Hash in Bucket 2
	.long	-594775205                      ; Hash in Bucket 2
.set Lset67, Ltypes2-Ltypes_begin       ; Offset in Bucket 2
	.long	Lset67
.set Lset68, Ltypes0-Ltypes_begin       ; Offset in Bucket 2
	.long	Lset68
.set Lset69, Ltypes1-Ltypes_begin       ; Offset in Bucket 2
	.long	Lset69
Ltypes2:
	.long	189                             ; int
	.long	1                               ; Num DIEs
	.long	331
	.short	36
	.byte	0
	.long	0
Ltypes0:
	.long	83                              ; char
	.long	1                               ; Num DIEs
	.long	80
	.short	36
	.byte	0
	.long	0
Ltypes1:
	.long	88                              ; __ARRAY_SIZE_TYPE__
	.long	1                               ; Num DIEs
	.long	87
	.short	36
	.byte	0
	.long	0
.subsections_via_symbols
	.section	__DWARF,__debug_line,regular,debug
Lsection_line:
Lline_table_start0:
