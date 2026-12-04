	.intel_syntax noprefix
	.file	"math_cpp.cpp"
	.text
	.globl	_ZN9vice_demo6squareEi          # -- Begin function _ZN9vice_demo6squareEi
	.prefalign	4, .Lfunc_end0, nop
	.type	_ZN9vice_demo6squareEi,@function
_ZN9vice_demo6squareEi:                 # @_ZN9vice_demo6squareEi
.Lfunc_begin0:
	.file	0 "." "tests/fixtures/sources\\math_cpp.cpp" md5 0x989d6e0d6a8758b5cfe799bff2bb5051
	.file	1 "tests/fixtures/sources" "math_cpp.cpp" md5 0x989d6e0d6a8758b5cfe799bff2bb5051
	.loc	1 3 0                           # tests/fixtures/sources/math_cpp.cpp:3:0
	.cfi_startproc
# %bb.0:
	mov	eax, edi
.Ltmp0:
	.loc	1 4 14 prologue_end             # tests/fixtures/sources/math_cpp.cpp:4:14
	imul	eax, edi
	.loc	1 4 5 is_stmt 0                 # tests/fixtures/sources/math_cpp.cpp:4:5
	ret
.Ltmp1:
.Lfunc_end0:
	.size	_ZN9vice_demo6squareEi, .Lfunc_end0-_ZN9vice_demo6squareEi
	.cfi_endproc
                                        # -- End function
	.globl	_ZN9vice_demo7computeEii        # -- Begin function _ZN9vice_demo7computeEii
	.prefalign	4, .Lfunc_end1, nop
	.type	_ZN9vice_demo7computeEii,@function
_ZN9vice_demo7computeEii:               # @_ZN9vice_demo7computeEii
.Lfunc_begin1:
	.cfi_startproc
# %bb.0:
	.loc	1 8 11 prologue_end is_stmt 1   # tests/fixtures/sources/math_cpp.cpp:8:11
	mov	ecx, edi
	imul	ecx, edi
	add	ecx, esi
	mov	eax, esi
	imul	eax, esi
	sub	eax, edi
	cmp	edi, esi
	cmovg	eax, ecx
	.loc	1 12 1                          # tests/fixtures/sources/math_cpp.cpp:12:1
	ret
.Ltmp2:
.Lfunc_end1:
	.size	_ZN9vice_demo7computeEii, .Lfunc_end1-_ZN9vice_demo7computeEii
	.cfi_endproc
                                        # -- End function
	.section	.debug_abbrev,"",@progbits
	.byte	1                               # Abbreviation Code
	.byte	17                              # DW_TAG_compile_unit
	.byte	0                               # DW_CHILDREN_no
	.byte	37                              # DW_AT_producer
	.byte	37                              # DW_FORM_strx1
	.byte	19                              # DW_AT_language
	.byte	5                               # DW_FORM_data2
	.byte	3                               # DW_AT_name
	.byte	37                              # DW_FORM_strx1
	.byte	114                             # DW_AT_str_offsets_base
	.byte	23                              # DW_FORM_sec_offset
	.byte	16                              # DW_AT_stmt_list
	.byte	23                              # DW_FORM_sec_offset
	.byte	27                              # DW_AT_comp_dir
	.byte	37                              # DW_FORM_strx1
	.byte	17                              # DW_AT_low_pc
	.byte	27                              # DW_FORM_addrx
	.byte	18                              # DW_AT_high_pc
	.byte	6                               # DW_FORM_data4
	.byte	115                             # DW_AT_addr_base
	.byte	23                              # DW_FORM_sec_offset
	.byte	0                               # EOM(1)
	.byte	0                               # EOM(2)
	.byte	0                               # EOM(3)
	.section	.debug_info,"",@progbits
.Lcu_begin0:
	.long	.Ldebug_info_end0-.Ldebug_info_start0 # Length of Unit
.Ldebug_info_start0:
	.short	5                               # DWARF version number
	.byte	1                               # DWARF Unit Type
	.byte	8                               # Address Size (in bytes)
	.long	.debug_abbrev                   # Offset Into Abbrev. Section
	.byte	1                               # Abbrev [1] 0xc:0x17 DW_TAG_compile_unit
	.byte	0                               # DW_AT_producer
	.short	33                              # DW_AT_language
	.byte	1                               # DW_AT_name
	.long	.Lstr_offsets_base0             # DW_AT_str_offsets_base
	.long	.Lline_table_start0             # DW_AT_stmt_list
	.byte	2                               # DW_AT_comp_dir
	.byte	0                               # DW_AT_low_pc
	.long	.Lfunc_end1-.Lfunc_begin0       # DW_AT_high_pc
	.long	.Laddr_table_base0              # DW_AT_addr_base
.Ldebug_info_end0:
	.section	.debug_str_offsets,"",@progbits
	.long	16                              # Length of String Offsets Set
	.short	5
	.short	0
.Lstr_offsets_base0:
	.section	.debug_str,"MS",@progbits,1
.Linfo_string0:
	.asciz	"clang version 23.1.7 (https://github.com/llvm/llvm-project 6532c21545b74e8dbc62183785d397da73e2442e)" # string offset=0 ; clang version 23.1.7 (https://github.com/llvm/llvm-project 6532c21545b74e8dbc62183785d397da73e2442e)
.Linfo_string1:
	.asciz	"tests/fixtures/sources\\math_cpp.cpp" # string offset=101 ; tests/fixtures/sources\math_cpp.cpp
.Linfo_string2:
	.asciz	"."                             # string offset=137 ; .
	.section	.debug_str_offsets,"",@progbits
	.long	.Linfo_string0
	.long	.Linfo_string1
	.long	.Linfo_string2
	.section	.debug_addr,"",@progbits
	.long	.Ldebug_addr_end0-.Ldebug_addr_start0 # Length of contribution
.Ldebug_addr_start0:
	.short	5                               # DWARF version number
	.byte	8                               # Address size
	.byte	0                               # Segment selector size
.Laddr_table_base0:
	.quad	.Lfunc_begin0
.Ldebug_addr_end0:
	.ident	"clang version 23.1.7 (https://github.com/llvm/llvm-project 6532c21545b74e8dbc62183785d397da73e2442e)"
	.section	".note.GNU-stack","",@progbits
	.addrsig
	.section	.debug_line,"",@progbits
.Lline_table_start0:
