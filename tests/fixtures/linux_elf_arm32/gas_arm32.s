	.text
	.syntax unified
	.eabi_attribute	67, "2.09"	@ Tag_conformance
	.eabi_attribute	6, 10	@ Tag_CPU_arch
	.eabi_attribute	7, 65	@ Tag_CPU_arch_profile
	.eabi_attribute	8, 1	@ Tag_ARM_ISA_use
	.eabi_attribute	9, 2	@ Tag_THUMB_ISA_use
	.fpu	vfpv3-d16
	.eabi_attribute	34, 1	@ Tag_CPU_unaligned_access
	.eabi_attribute	15, 1	@ Tag_ABI_PCS_RW_data
	.eabi_attribute	16, 1	@ Tag_ABI_PCS_RO_data
	.eabi_attribute	17, 2	@ Tag_ABI_PCS_GOT_use
	.eabi_attribute	20, 1	@ Tag_ABI_FP_denormal
	.eabi_attribute	21, 0	@ Tag_ABI_FP_exceptions
	.eabi_attribute	23, 3	@ Tag_ABI_FP_number_model
	.eabi_attribute	24, 1	@ Tag_ABI_align_needed
	.eabi_attribute	25, 1	@ Tag_ABI_align_preserved
	.eabi_attribute	28, 1	@ Tag_ABI_VFP_args
	.eabi_attribute	38, 1	@ Tag_ABI_FP_16bit_format
	.eabi_attribute	18, 4	@ Tag_ABI_PCS_wchar_t
	.eabi_attribute	26, 2	@ Tag_ABI_enum_size
	.eabi_attribute	14, 0	@ Tag_ABI_PCS_R9_use
	.file	"arm_immediates.c"
	.file	0 "." "tests/fixtures/sources/arm_immediates.c" md5 0x97c2d7bb7f5efde2970b269ca1e03fdf
	.globl	load_field                      @ -- Begin function load_field
	.p2align	2
	.type	load_field,%function
	.code	32                              @ @load_field
load_field:
.Lfunc_begin0:
	.fnstart
	.cfi_sections .debug_frame
	.cfi_startproc
@ %bb.0:
	@DEBUG_VALUE: load_field:p <- $r0
	.loc	0 6 15 prologue_end             @ tests/fixtures/sources/arm_immediates.c:6:15
	ldr	r0, [r0, #8]
.Ltmp0:
	@DEBUG_VALUE: load_field:p <- [DW_OP_LLVM_entry_value 1] $r0
	.loc	0 6 17 is_stmt 0                @ tests/fixtures/sources/arm_immediates.c:6:17
	add	r0, r0, #42
	.loc	0 6 5                           @ tests/fixtures/sources/arm_immediates.c:6:5
	bx	lr
.Ltmp1:
.Lfunc_end0:
	.size	load_field, .Lfunc_end0-load_field
	.cfi_endproc
	.cantunwind
	.fnend
                                        @ -- End function
	.globl	describe                        @ -- Begin function describe
	.p2align	2
	.type	describe,%function
	.code	32                              @ @describe
describe:
.Lfunc_begin1:
	.fnstart
	.cfi_startproc
@ %bb.0:
	@DEBUG_VALUE: describe:i <- $r0
	.loc	0 10 5 prologue_end is_stmt 1   @ tests/fixtures/sources/arm_immediates.c:10:5
	cmp	r0, #4
	ldrhi	r0, .LCPI1_0
.Ltmp2:
	@DEBUG_VALUE: describe:i <- [DW_OP_LLVM_entry_value 1] $r0
	.loc	0 0 5 is_stmt 0                 @ tests/fixtures/sources/arm_immediates.c:0:5
.LPC1_0:
	addhi	r0, pc, r0
	.loc	0 18 1 is_stmt 1                @ tests/fixtures/sources/arm_immediates.c:18:1
	bxhi	lr
.Ltmp3:
.LBB1_1:
	@DEBUG_VALUE: describe:i <- [DW_OP_LLVM_entry_value 1] $r0
	.loc	0 10 5                          @ tests/fixtures/sources/arm_immediates.c:10:5
	ldr	r1, .LCPI1_1
.LPC1_1:
	add	r1, pc, r1
	ldr	r0, [r1, r0, lsl #2]
	.loc	0 18 1                          @ tests/fixtures/sources/arm_immediates.c:18:1
	bx	lr
.Ltmp4:
	.p2align	2
@ %bb.2:
	.loc	0 0 1 is_stmt 0                 @ tests/fixtures/sources/arm_immediates.c:0:1
.LCPI1_0:
	.long	.L.str.5-(.LPC1_0+8)
.LCPI1_1:
	.long	.Lswitch.table.describe-(.LPC1_1+8)
.Lfunc_end1:
	.size	describe, .Lfunc_end1-describe
	.cfi_endproc
	.cantunwind
	.fnend
                                        @ -- End function
	.type	.L.str,%object                  @ @.str
	.section	.rodata.str1.1,"aMS",%progbits,1
.L.str:
	.asciz	"zero"
	.size	.L.str, 5

	.type	.L.str.1,%object                @ @.str.1
.L.str.1:
	.asciz	"one # hash"
	.size	.L.str.1, 11

	.type	.L.str.2,%object                @ @.str.2
.L.str.2:
	.asciz	"two; semi"
	.size	.L.str.2, 10

	.type	.L.str.3,%object                @ @.str.3
.L.str.3:
	.asciz	"three @ at"
	.size	.L.str.3, 11

	.type	.L.str.4,%object                @ @.str.4
.L.str.4:
	.asciz	"four // slash"
	.size	.L.str.4, 14

	.type	.L.str.5,%object                @ @.str.5
.L.str.5:
	.asciz	"many"
	.size	.L.str.5, 5

	.type	.Lswitch.table.describe,%object @ @switch.table.describe
	.section	.data.rel.ro,"aw",%progbits
	.p2align	2, 0x0
.Lswitch.table.describe:
	.long	.L.str
	.long	.L.str.1
	.long	.L.str.2
	.long	.L.str.3
	.long	.L.str.4
	.size	.Lswitch.table.describe, 20

	.section	.debug_loclists,"",%progbits
	.long	.Ldebug_list_header_end0-.Ldebug_list_header_start0 @ Length
.Ldebug_list_header_start0:
	.short	5                               @ Version
	.byte	4                               @ Address size
	.byte	0                               @ Segment selector size
	.long	2                               @ Offset entry count
.Lloclists_table_base0:
	.long	.Ldebug_loc0-.Lloclists_table_base0
	.long	.Ldebug_loc1-.Lloclists_table_base0
.Ldebug_loc0:
	.byte	4                               @ DW_LLE_offset_pair
	.uleb128 .Lfunc_begin0-.Lfunc_begin0    @   starting offset
	.uleb128 .Ltmp0-.Lfunc_begin0           @   ending offset
	.byte	1                               @ Loc expr size
	.byte	80                              @ DW_OP_reg0
	.byte	4                               @ DW_LLE_offset_pair
	.uleb128 .Ltmp0-.Lfunc_begin0           @   starting offset
	.uleb128 .Lfunc_end0-.Lfunc_begin0      @   ending offset
	.byte	4                               @ Loc expr size
	.byte	163                             @ DW_OP_entry_value
	.byte	1                               @ 1
	.byte	80                              @ DW_OP_reg0
	.byte	159                             @ DW_OP_stack_value
	.byte	0                               @ DW_LLE_end_of_list
.Ldebug_loc1:
	.byte	4                               @ DW_LLE_offset_pair
	.uleb128 .Lfunc_begin1-.Lfunc_begin0    @   starting offset
	.uleb128 .Ltmp2-.Lfunc_begin0           @   ending offset
	.byte	1                               @ Loc expr size
	.byte	80                              @ DW_OP_reg0
	.byte	4                               @ DW_LLE_offset_pair
	.uleb128 .Ltmp2-.Lfunc_begin0           @   starting offset
	.uleb128 .Ltmp4-.Lfunc_begin0           @   ending offset
	.byte	4                               @ Loc expr size
	.byte	163                             @ DW_OP_entry_value
	.byte	1                               @ 1
	.byte	80                              @ DW_OP_reg0
	.byte	159                             @ DW_OP_stack_value
	.byte	0                               @ DW_LLE_end_of_list
.Ldebug_list_header_end0:
	.section	.debug_abbrev,"",%progbits
	.byte	1                               @ Abbreviation Code
	.byte	17                              @ DW_TAG_compile_unit
	.byte	1                               @ DW_CHILDREN_yes
	.byte	37                              @ DW_AT_producer
	.byte	37                              @ DW_FORM_strx1
	.byte	19                              @ DW_AT_language
	.byte	5                               @ DW_FORM_data2
	.byte	3                               @ DW_AT_name
	.byte	37                              @ DW_FORM_strx1
	.byte	114                             @ DW_AT_str_offsets_base
	.byte	23                              @ DW_FORM_sec_offset
	.byte	16                              @ DW_AT_stmt_list
	.byte	23                              @ DW_FORM_sec_offset
	.byte	27                              @ DW_AT_comp_dir
	.byte	37                              @ DW_FORM_strx1
	.byte	17                              @ DW_AT_low_pc
	.byte	27                              @ DW_FORM_addrx
	.byte	18                              @ DW_AT_high_pc
	.byte	6                               @ DW_FORM_data4
	.byte	115                             @ DW_AT_addr_base
	.byte	23                              @ DW_FORM_sec_offset
	.ascii	"\214\001"                      @ DW_AT_loclists_base
	.byte	23                              @ DW_FORM_sec_offset
	.byte	0                               @ EOM(1)
	.byte	0                               @ EOM(2)
	.byte	2                               @ Abbreviation Code
	.byte	52                              @ DW_TAG_variable
	.byte	0                               @ DW_CHILDREN_no
	.byte	73                              @ DW_AT_type
	.byte	19                              @ DW_FORM_ref4
	.byte	58                              @ DW_AT_decl_file
	.byte	11                              @ DW_FORM_data1
	.byte	59                              @ DW_AT_decl_line
	.byte	11                              @ DW_FORM_data1
	.byte	2                               @ DW_AT_location
	.byte	24                              @ DW_FORM_exprloc
	.byte	0                               @ EOM(1)
	.byte	0                               @ EOM(2)
	.byte	3                               @ Abbreviation Code
	.byte	1                               @ DW_TAG_array_type
	.byte	1                               @ DW_CHILDREN_yes
	.byte	73                              @ DW_AT_type
	.byte	19                              @ DW_FORM_ref4
	.byte	0                               @ EOM(1)
	.byte	0                               @ EOM(2)
	.byte	4                               @ Abbreviation Code
	.byte	33                              @ DW_TAG_subrange_type
	.byte	0                               @ DW_CHILDREN_no
	.byte	73                              @ DW_AT_type
	.byte	19                              @ DW_FORM_ref4
	.byte	55                              @ DW_AT_count
	.byte	11                              @ DW_FORM_data1
	.byte	0                               @ EOM(1)
	.byte	0                               @ EOM(2)
	.byte	5                               @ Abbreviation Code
	.byte	36                              @ DW_TAG_base_type
	.byte	0                               @ DW_CHILDREN_no
	.byte	3                               @ DW_AT_name
	.byte	37                              @ DW_FORM_strx1
	.byte	62                              @ DW_AT_encoding
	.byte	11                              @ DW_FORM_data1
	.byte	11                              @ DW_AT_byte_size
	.byte	11                              @ DW_FORM_data1
	.byte	0                               @ EOM(1)
	.byte	0                               @ EOM(2)
	.byte	6                               @ Abbreviation Code
	.byte	36                              @ DW_TAG_base_type
	.byte	0                               @ DW_CHILDREN_no
	.byte	3                               @ DW_AT_name
	.byte	37                              @ DW_FORM_strx1
	.byte	11                              @ DW_AT_byte_size
	.byte	11                              @ DW_FORM_data1
	.byte	62                              @ DW_AT_encoding
	.byte	11                              @ DW_FORM_data1
	.byte	0                               @ EOM(1)
	.byte	0                               @ EOM(2)
	.byte	7                               @ Abbreviation Code
	.byte	46                              @ DW_TAG_subprogram
	.byte	1                               @ DW_CHILDREN_yes
	.byte	17                              @ DW_AT_low_pc
	.byte	27                              @ DW_FORM_addrx
	.byte	18                              @ DW_AT_high_pc
	.byte	6                               @ DW_FORM_data4
	.byte	64                              @ DW_AT_frame_base
	.byte	24                              @ DW_FORM_exprloc
	.byte	122                             @ DW_AT_call_all_calls
	.byte	25                              @ DW_FORM_flag_present
	.byte	3                               @ DW_AT_name
	.byte	37                              @ DW_FORM_strx1
	.byte	58                              @ DW_AT_decl_file
	.byte	11                              @ DW_FORM_data1
	.byte	59                              @ DW_AT_decl_line
	.byte	11                              @ DW_FORM_data1
	.byte	39                              @ DW_AT_prototyped
	.byte	25                              @ DW_FORM_flag_present
	.byte	73                              @ DW_AT_type
	.byte	19                              @ DW_FORM_ref4
	.byte	63                              @ DW_AT_external
	.byte	25                              @ DW_FORM_flag_present
	.byte	0                               @ EOM(1)
	.byte	0                               @ EOM(2)
	.byte	8                               @ Abbreviation Code
	.byte	5                               @ DW_TAG_formal_parameter
	.byte	0                               @ DW_CHILDREN_no
	.byte	2                               @ DW_AT_location
	.byte	34                              @ DW_FORM_loclistx
	.byte	3                               @ DW_AT_name
	.byte	37                              @ DW_FORM_strx1
	.byte	58                              @ DW_AT_decl_file
	.byte	11                              @ DW_FORM_data1
	.byte	59                              @ DW_AT_decl_line
	.byte	11                              @ DW_FORM_data1
	.byte	73                              @ DW_AT_type
	.byte	19                              @ DW_FORM_ref4
	.byte	0                               @ EOM(1)
	.byte	0                               @ EOM(2)
	.byte	9                               @ Abbreviation Code
	.byte	15                              @ DW_TAG_pointer_type
	.byte	0                               @ DW_CHILDREN_no
	.byte	73                              @ DW_AT_type
	.byte	19                              @ DW_FORM_ref4
	.byte	0                               @ EOM(1)
	.byte	0                               @ EOM(2)
	.byte	10                              @ Abbreviation Code
	.byte	38                              @ DW_TAG_const_type
	.byte	0                               @ DW_CHILDREN_no
	.byte	73                              @ DW_AT_type
	.byte	19                              @ DW_FORM_ref4
	.byte	0                               @ EOM(1)
	.byte	0                               @ EOM(2)
	.byte	11                              @ Abbreviation Code
	.byte	19                              @ DW_TAG_structure_type
	.byte	1                               @ DW_CHILDREN_yes
	.byte	3                               @ DW_AT_name
	.byte	37                              @ DW_FORM_strx1
	.byte	11                              @ DW_AT_byte_size
	.byte	11                              @ DW_FORM_data1
	.byte	58                              @ DW_AT_decl_file
	.byte	11                              @ DW_FORM_data1
	.byte	59                              @ DW_AT_decl_line
	.byte	11                              @ DW_FORM_data1
	.byte	0                               @ EOM(1)
	.byte	0                               @ EOM(2)
	.byte	12                              @ Abbreviation Code
	.byte	13                              @ DW_TAG_member
	.byte	0                               @ DW_CHILDREN_no
	.byte	3                               @ DW_AT_name
	.byte	37                              @ DW_FORM_strx1
	.byte	73                              @ DW_AT_type
	.byte	19                              @ DW_FORM_ref4
	.byte	58                              @ DW_AT_decl_file
	.byte	11                              @ DW_FORM_data1
	.byte	59                              @ DW_AT_decl_line
	.byte	11                              @ DW_FORM_data1
	.byte	56                              @ DW_AT_data_member_location
	.byte	11                              @ DW_FORM_data1
	.byte	0                               @ EOM(1)
	.byte	0                               @ EOM(2)
	.byte	0                               @ EOM(3)
	.section	.debug_info,"",%progbits
.Lcu_begin0:
	.long	.Ldebug_info_end0-.Ldebug_info_start0 @ Length of Unit
.Ldebug_info_start0:
	.short	5                               @ DWARF version number
	.byte	1                               @ DWARF Unit Type
	.byte	4                               @ Address Size (in bytes)
	.long	.debug_abbrev                   @ Offset Into Abbrev. Section
	.byte	1                               @ Abbrev [1] 0xc:0xf6 DW_TAG_compile_unit
	.byte	0                               @ DW_AT_producer
	.short	29                              @ DW_AT_language
	.byte	1                               @ DW_AT_name
	.long	.Lstr_offsets_base0             @ DW_AT_str_offsets_base
	.long	.Lline_table_start0             @ DW_AT_stmt_list
	.byte	2                               @ DW_AT_comp_dir
	.byte	6                               @ DW_AT_low_pc
	.long	.Lfunc_end1-.Lfunc_begin0       @ DW_AT_high_pc
	.long	.Laddr_table_base0              @ DW_AT_addr_base
	.long	.Lloclists_table_base0          @ DW_AT_loclists_base
	.byte	2                               @ Abbrev [2] 0x27:0xa DW_TAG_variable
	.long	49                              @ DW_AT_type
	.byte	0                               @ DW_AT_decl_file
	.byte	11                              @ DW_AT_decl_line
	.byte	2                               @ DW_AT_location
	.byte	161
	.byte	0
	.byte	3                               @ Abbrev [3] 0x31:0xc DW_TAG_array_type
	.long	61                              @ DW_AT_type
	.byte	4                               @ Abbrev [4] 0x36:0x6 DW_TAG_subrange_type
	.long	65                              @ DW_AT_type
	.byte	5                               @ DW_AT_count
	.byte	0                               @ End Of Children Mark
	.byte	5                               @ Abbrev [5] 0x3d:0x4 DW_TAG_base_type
	.byte	3                               @ DW_AT_name
	.byte	8                               @ DW_AT_encoding
	.byte	1                               @ DW_AT_byte_size
	.byte	6                               @ Abbrev [6] 0x41:0x4 DW_TAG_base_type
	.byte	4                               @ DW_AT_name
	.byte	8                               @ DW_AT_byte_size
	.byte	7                               @ DW_AT_encoding
	.byte	2                               @ Abbrev [2] 0x45:0xa DW_TAG_variable
	.long	79                              @ DW_AT_type
	.byte	0                               @ DW_AT_decl_file
	.byte	12                              @ DW_AT_decl_line
	.byte	2                               @ DW_AT_location
	.byte	161
	.byte	1
	.byte	3                               @ Abbrev [3] 0x4f:0xc DW_TAG_array_type
	.long	61                              @ DW_AT_type
	.byte	4                               @ Abbrev [4] 0x54:0x6 DW_TAG_subrange_type
	.long	65                              @ DW_AT_type
	.byte	11                              @ DW_AT_count
	.byte	0                               @ End Of Children Mark
	.byte	2                               @ Abbrev [2] 0x5b:0xa DW_TAG_variable
	.long	101                             @ DW_AT_type
	.byte	0                               @ DW_AT_decl_file
	.byte	13                              @ DW_AT_decl_line
	.byte	2                               @ DW_AT_location
	.byte	161
	.byte	2
	.byte	3                               @ Abbrev [3] 0x65:0xc DW_TAG_array_type
	.long	61                              @ DW_AT_type
	.byte	4                               @ Abbrev [4] 0x6a:0x6 DW_TAG_subrange_type
	.long	65                              @ DW_AT_type
	.byte	10                              @ DW_AT_count
	.byte	0                               @ End Of Children Mark
	.byte	2                               @ Abbrev [2] 0x71:0xa DW_TAG_variable
	.long	79                              @ DW_AT_type
	.byte	0                               @ DW_AT_decl_file
	.byte	14                              @ DW_AT_decl_line
	.byte	2                               @ DW_AT_location
	.byte	161
	.byte	3
	.byte	2                               @ Abbrev [2] 0x7b:0xa DW_TAG_variable
	.long	133                             @ DW_AT_type
	.byte	0                               @ DW_AT_decl_file
	.byte	15                              @ DW_AT_decl_line
	.byte	2                               @ DW_AT_location
	.byte	161
	.byte	4
	.byte	3                               @ Abbrev [3] 0x85:0xc DW_TAG_array_type
	.long	61                              @ DW_AT_type
	.byte	4                               @ Abbrev [4] 0x8a:0x6 DW_TAG_subrange_type
	.long	65                              @ DW_AT_type
	.byte	14                              @ DW_AT_count
	.byte	0                               @ End Of Children Mark
	.byte	2                               @ Abbrev [2] 0x91:0xa DW_TAG_variable
	.long	49                              @ DW_AT_type
	.byte	0                               @ DW_AT_decl_file
	.byte	16                              @ DW_AT_decl_line
	.byte	2                               @ DW_AT_location
	.byte	161
	.byte	5
	.byte	7                               @ Abbrev [7] 0x9b:0x19 DW_TAG_subprogram
	.byte	6                               @ DW_AT_low_pc
	.long	.Lfunc_end0-.Lfunc_begin0       @ DW_AT_high_pc
	.byte	1                               @ DW_AT_frame_base
	.byte	93
                                        @ DW_AT_call_all_calls
	.byte	5                               @ DW_AT_name
	.byte	0                               @ DW_AT_decl_file
	.byte	5                               @ DW_AT_decl_line
                                        @ DW_AT_prototyped
	.long	205                             @ DW_AT_type
                                        @ DW_AT_external
	.byte	8                               @ Abbrev [8] 0xaa:0x9 DW_TAG_formal_parameter
	.byte	0                               @ DW_AT_location
	.byte	8                               @ DW_AT_name
	.byte	0                               @ DW_AT_decl_file
	.byte	5                               @ DW_AT_decl_line
	.long	219                             @ DW_AT_type
	.byte	0                               @ End Of Children Mark
	.byte	7                               @ Abbrev [7] 0xb4:0x19 DW_TAG_subprogram
	.byte	7                               @ DW_AT_low_pc
	.long	.Lfunc_end1-.Lfunc_begin1       @ DW_AT_high_pc
	.byte	1                               @ DW_AT_frame_base
	.byte	93
                                        @ DW_AT_call_all_calls
	.byte	7                               @ DW_AT_name
	.byte	0                               @ DW_AT_decl_file
	.byte	9                               @ DW_AT_decl_line
                                        @ DW_AT_prototyped
	.long	209                             @ DW_AT_type
                                        @ DW_AT_external
	.byte	8                               @ Abbrev [8] 0xc3:0x9 DW_TAG_formal_parameter
	.byte	1                               @ DW_AT_location
	.byte	13                              @ DW_AT_name
	.byte	0                               @ DW_AT_decl_file
	.byte	9                               @ DW_AT_decl_line
	.long	205                             @ DW_AT_type
	.byte	0                               @ End Of Children Mark
	.byte	5                               @ Abbrev [5] 0xcd:0x4 DW_TAG_base_type
	.byte	6                               @ DW_AT_name
	.byte	5                               @ DW_AT_encoding
	.byte	4                               @ DW_AT_byte_size
	.byte	9                               @ Abbrev [9] 0xd1:0x5 DW_TAG_pointer_type
	.long	214                             @ DW_AT_type
	.byte	10                              @ Abbrev [10] 0xd6:0x5 DW_TAG_const_type
	.long	61                              @ DW_AT_type
	.byte	9                               @ Abbrev [9] 0xdb:0x5 DW_TAG_pointer_type
	.long	224                             @ DW_AT_type
	.byte	11                              @ Abbrev [11] 0xe0:0x21 DW_TAG_structure_type
	.byte	12                              @ DW_AT_name
	.byte	12                              @ DW_AT_byte_size
	.byte	0                               @ DW_AT_decl_file
	.byte	1                               @ DW_AT_decl_line
	.byte	12                              @ Abbrev [12] 0xe5:0x9 DW_TAG_member
	.byte	9                               @ DW_AT_name
	.long	205                             @ DW_AT_type
	.byte	0                               @ DW_AT_decl_file
	.byte	2                               @ DW_AT_decl_line
	.byte	0                               @ DW_AT_data_member_location
	.byte	12                              @ Abbrev [12] 0xee:0x9 DW_TAG_member
	.byte	10                              @ DW_AT_name
	.long	205                             @ DW_AT_type
	.byte	0                               @ DW_AT_decl_file
	.byte	2                               @ DW_AT_decl_line
	.byte	4                               @ DW_AT_data_member_location
	.byte	12                              @ Abbrev [12] 0xf7:0x9 DW_TAG_member
	.byte	11                              @ DW_AT_name
	.long	205                             @ DW_AT_type
	.byte	0                               @ DW_AT_decl_file
	.byte	2                               @ DW_AT_decl_line
	.byte	8                               @ DW_AT_data_member_location
	.byte	0                               @ End Of Children Mark
	.byte	0                               @ End Of Children Mark
.Ldebug_info_end0:
	.section	.debug_str_offsets,"",%progbits
	.long	60                              @ Length of String Offsets Set
	.short	5
	.short	0
.Lstr_offsets_base0:
	.section	.debug_str,"MS",%progbits,1
.Linfo_string0:
	.asciz	"Ubuntu clang version 18.1.3 (1ubuntu1)" @ string offset=0
.Linfo_string1:
	.asciz	"tests/fixtures/sources/arm_immediates.c" @ string offset=39
.Linfo_string2:
	.asciz	"."                             @ string offset=79
.Linfo_string3:
	.asciz	"char"                          @ string offset=81
.Linfo_string4:
	.asciz	"__ARRAY_SIZE_TYPE__"           @ string offset=86
.Linfo_string5:
	.asciz	"load_field"                    @ string offset=106
.Linfo_string6:
	.asciz	"int"                           @ string offset=117
.Linfo_string7:
	.asciz	"describe"                      @ string offset=121
.Linfo_string8:
	.asciz	"p"                             @ string offset=130
.Linfo_string9:
	.asciz	"a"                             @ string offset=132
.Linfo_string10:
	.asciz	"b"                             @ string offset=134
.Linfo_string11:
	.asciz	"c"                             @ string offset=136
.Linfo_string12:
	.asciz	"vice_pair"                     @ string offset=138
.Linfo_string13:
	.asciz	"i"                             @ string offset=148
	.section	.debug_str_offsets,"",%progbits
	.long	.Linfo_string0
	.long	.Linfo_string1
	.long	.Linfo_string2
	.long	.Linfo_string3
	.long	.Linfo_string4
	.long	.Linfo_string5
	.long	.Linfo_string6
	.long	.Linfo_string7
	.long	.Linfo_string8
	.long	.Linfo_string9
	.long	.Linfo_string10
	.long	.Linfo_string11
	.long	.Linfo_string12
	.long	.Linfo_string13
	.section	.debug_addr,"",%progbits
	.long	.Ldebug_addr_end0-.Ldebug_addr_start0 @ Length of contribution
.Ldebug_addr_start0:
	.short	5                               @ DWARF version number
	.byte	4                               @ Address size
	.byte	0                               @ Segment selector size
.Laddr_table_base0:
	.long	.L.str
	.long	.L.str.1
	.long	.L.str.2
	.long	.L.str.3
	.long	.L.str.4
	.long	.L.str.5
	.long	.Lfunc_begin0
	.long	.Lfunc_begin1
.Ldebug_addr_end0:
	.ident	"Ubuntu clang version 18.1.3 (1ubuntu1)"
	.section	".note.GNU-stack","",%progbits
	.addrsig
	.eabi_attribute	30, 1	@ Tag_ABI_optimization_goals
	.section	.debug_line,"",%progbits
.Lline_table_start0:
