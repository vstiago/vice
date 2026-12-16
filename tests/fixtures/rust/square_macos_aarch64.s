	.build_version macos, 11, 0
	.section	__TEXT,__text,regular,pure_instructions
	.globl	_vice_square
	.p2align	2
_vice_square:
Lfunc_begin0:
	.cfi_startproc
	.file	1 "/rustc/0ef1bc386059596dada8fb65b50425aab2ea637a" "library/core/src/num/int_macros.rs"
	.loc	1 2262 13 prologue_end
	mul	w0, w0, w0
Ltmp0:
	.file	2 "<anon>"
	.loc	2 4 2
	ret
Ltmp1:
Lfunc_end0:
	.cfi_endproc

	.section	__DWARF,__debug_abbrev,regular,debug
Lsection_abbrev:
	.byte	1
	.byte	17
	.byte	1
	.byte	37
	.byte	14
	.byte	19
	.byte	5
	.byte	3
	.byte	14
	.byte	16
	.byte	23
	.byte	27
	.byte	14
	.byte	17
	.byte	1
	.byte	18
	.byte	6
	.byte	0
	.byte	0
	.byte	2
	.byte	57
	.byte	1
	.byte	3
	.byte	14
	.byte	0
	.byte	0
	.byte	3
	.byte	46
	.byte	0
	.byte	110
	.byte	14
	.byte	3
	.byte	14
	.byte	58
	.byte	11
	.byte	59
	.byte	5
	.byte	32
	.byte	11
	.byte	0
	.byte	0
	.byte	4
	.byte	46
	.byte	1
	.byte	17
	.byte	1
	.byte	18
	.byte	6
	.ascii	"\347\177"
	.byte	25
	.byte	64
	.byte	24
	.byte	3
	.byte	14
	.byte	58
	.byte	11
	.byte	59
	.byte	11
	.byte	63
	.byte	25
	.byte	0
	.byte	0
	.byte	5
	.byte	29
	.byte	0
	.byte	49
	.byte	19
	.byte	17
	.byte	1
	.byte	18
	.byte	6
	.byte	88
	.byte	11
	.byte	89
	.byte	11
	.byte	87
	.byte	11
	.byte	0
	.byte	0
	.byte	0
	.section	__DWARF,__debug_info,regular,debug
Lsection_info:
Lcu_begin0:
Lset0 = Ldebug_info_end0-Ldebug_info_start0
	.long	Lset0
Ldebug_info_start0:
	.short	4
Lset1 = Lsection_abbrev-Lsection_abbrev
	.long	Lset1
	.byte	8
	.byte	1
	.long	0
	.short	28
	.long	58
Lset2 = Lline_table_start0-Lsection_line
	.long	Lset2
	.long	101
	.quad	Lfunc_begin0
Lset3 = Lfunc_end0-Lfunc_begin0
	.long	Lset3
	.byte	2
	.long	106
	.byte	2
	.long	111
	.byte	2
	.long	115
	.byte	3
	.long	124
	.long	173
	.byte	1
	.short	2261
	.byte	1
	.byte	0
	.byte	0
	.byte	0
	.byte	2
	.long	186
	.byte	4
	.quad	Lfunc_begin0
Lset4 = Lfunc_end0-Lfunc_begin0
	.long	Lset4

	.byte	1
	.byte	111
	.long	195
	.byte	2
	.byte	2

	.byte	5
	.long	57
	.quad	Lfunc_begin0
Lset5 = Ltmp0-Lfunc_begin0
	.long	Lset5
	.byte	2
	.byte	3
	.byte	7
	.byte	0
	.byte	0
	.byte	0
Ldebug_info_end0:
	.section	__TEXT,__text,regular,pure_instructions
Lsec_end0:
	.section	__DWARF,__debug_aranges,regular,debug
	.long	44
	.short	2
Lset6 = Lcu_begin0-Lsection_info
	.long	Lset6
	.byte	8
	.byte	0
	.space	4,255
	.quad	Lfunc_begin0
Lset7 = Lsec_end0-Lfunc_begin0
	.quad	Lset7
	.quad	0
	.quad	0
	.section	__DWARF,__debug_str,regular,debug
Linfo_string:
	.asciz	"clang LLVM (rustc version 1.100.0 (0ef1bc386 2026-11-09))"
	.asciz	"rust_out/@/rust_out.7521c7f35f440609-cgu.0"
	.asciz	"/tmp"
	.asciz	"core"
	.asciz	"num"
	.asciz	"{impl#2}"
	.asciz	"_RNvMs0_NtCsjSAAZcmtVt9_4core3numl12wrapping_mul"
	.asciz	"wrapping_mul"
	.asciz	"rust_out"
	.asciz	"vice_square"
	.section	__DWARF,__apple_names,regular,debug
Lnames_begin:
	.long	1212240712
	.short	1
	.short	0
	.long	3
	.long	3
	.long	12
	.long	0
	.long	1
	.short	1
	.short	6
	.long	-1
	.long	-1
	.long	0
	.long	-628522556
	.long	-217864358
	.long	-202376324
Lset8 = LNames2-Lnames_begin
	.long	Lset8
Lset9 = LNames1-Lnames_begin
	.long	Lset9
Lset10 = LNames0-Lnames_begin
	.long	Lset10
LNames2:
	.long	124
	.long	1
	.long	99
	.long	0
LNames1:
	.long	173
	.long	1
	.long	99
	.long	0
LNames0:
	.long	195
	.long	1
	.long	78
	.long	0
	.section	__DWARF,__apple_objc,regular,debug
Lobjc_begin:
	.long	1212240712
	.short	1
	.short	0
	.long	1
	.long	0
	.long	12
	.long	0
	.long	1
	.short	1
	.short	6
	.long	-1
	.section	__DWARF,__apple_namespac,regular,debug
Lnamespac_begin:
	.long	1212240712
	.short	1
	.short	0
	.long	4
	.long	4
	.long	12
	.long	0
	.long	1
	.short	1
	.short	6
	.long	0
	.long	1
	.long	2
	.long	-1
	.long	-1738516732
	.long	193500757
	.long	2090156110
	.long	-200526614
Lset11 = Lnamespac2-Lnamespac_begin
	.long	Lset11
Lset12 = Lnamespac1-Lnamespac_begin
	.long	Lset12
Lset13 = Lnamespac0-Lnamespac_begin
	.long	Lset13
Lset14 = Lnamespac3-Lnamespac_begin
	.long	Lset14
Lnamespac2:
	.long	115
	.long	1
	.long	52
	.long	0
Lnamespac1:
	.long	111
	.long	1
	.long	47
	.long	0
Lnamespac0:
	.long	106
	.long	1
	.long	42
	.long	0
Lnamespac3:
	.long	186
	.long	1
	.long	73
	.long	0
	.section	__DWARF,__apple_types,regular,debug
Ltypes_begin:
	.long	1212240712
	.short	1
	.short	0
	.long	1
	.long	0
	.long	20
	.long	0
	.long	3
	.short	1
	.short	6
	.short	3
	.short	5
	.short	4
	.short	11
	.long	-1
.subsections_via_symbols
	.section	__DWARF,__debug_line,regular,debug
Lsection_line:
Lline_table_start0:
