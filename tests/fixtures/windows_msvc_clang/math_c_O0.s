	.def	@feat.00;
	.scl	3;
	.type	0;
	.endef
	.globl	@feat.00
@feat.00 = 0
	.intel_syntax noprefix
	.file	"math_c.c"
	.def	add;
	.scl	2;
	.type	32;
	.endef
	.text
	.globl	add                             # -- Begin function add
	.p2align	4
add:                                    # @add
.Lfunc_begin0:
	.cv_func_id 0
	.cv_file	1 ".\\tests\\fixtures\\sources\\math_c.c" "F9747A81FBFF4489BB47F291F069FADF" 1
	.cv_loc	0 1 1 0                         # tests/fixtures/sources/math_c.c:1:0
.seh_proc add
# %bb.0:
	sub	rsp, 16
	.seh_stackalloc 16
	.seh_endprologue
	mov	dword ptr [rsp + 8], edx
	mov	dword ptr [rsp + 4], ecx
.Ltmp0:
	.cv_loc	0 1 2 0                         # tests/fixtures/sources/math_c.c:2:0
	mov	eax, dword ptr [rsp + 4]
	add	eax, dword ptr [rsp + 8]
	mov	dword ptr [rsp], eax
	.cv_loc	0 1 3 0                         # tests/fixtures/sources/math_c.c:3:0
	cmp	dword ptr [rsp], 10
	jle	.LBB0_2
# %bb.1:
	.cv_loc	0 1 4 0                         # tests/fixtures/sources/math_c.c:4:0
	mov	eax, dword ptr [rsp]
	shl	eax
	mov	dword ptr [rsp + 12], eax
	jmp	.LBB0_3
.LBB0_2:
	.cv_loc	0 1 6 0                         # tests/fixtures/sources/math_c.c:6:0
	mov	eax, dword ptr [rsp]
	mov	dword ptr [rsp + 12], eax
.LBB0_3:
	.cv_loc	0 1 7 0                         # tests/fixtures/sources/math_c.c:7:0
	mov	eax, dword ptr [rsp + 12]
	.seh_startepilogue
	add	rsp, 16
	.seh_endepilogue
	ret
.Ltmp1:
.Lfunc_end0:
	.seh_endproc
                                        # -- End function
	.def	main;
	.scl	2;
	.type	32;
	.endef
	.globl	main                            # -- Begin function main
	.p2align	4
main:                                   # @main
.Lfunc_begin1:
	.cv_func_id 1
	.cv_loc	1 1 9 0                         # tests/fixtures/sources/math_c.c:9:0
.seh_proc main
# %bb.0:
	sub	rsp, 40
	.seh_stackalloc 40
	.seh_endprologue
	mov	dword ptr [rsp + 36], 0
.Ltmp2:
	.cv_loc	1 1 10 0                        # tests/fixtures/sources/math_c.c:10:0
	mov	ecx, 3
	mov	edx, 8
	call	add
	nop
	.seh_startepilogue
	add	rsp, 40
	.seh_endepilogue
	ret
.Ltmp3:
.Lfunc_end1:
	.seh_endproc
                                        # -- End function
	.section	.debug$S,"dr"
	.p2align	2, 0x0
	.long	4                               # Debug section magic
	.long	241
	.long	.Ltmp5-.Ltmp4                   # Subsection size
.Ltmp4:
	.short	.Ltmp7-.Ltmp6                   # Record length
.Ltmp6:
	.short	4353                            # Record kind: S_OBJNAME
	.long	0                               # Signature
	.byte	0                               # Object name
	.p2align	2, 0x0
.Ltmp7:
	.short	.Ltmp9-.Ltmp8                   # Record length
.Ltmp8:
	.short	4412                            # Record kind: S_COMPILE3
	.long	0                               # Flags and language
	.short	208                             # CPUType
	.short	23                              # Frontend version
	.short	1
	.short	7
	.short	0
	.short	23017                           # Backend version
	.short	0
	.short	0
	.short	0
	.asciz	"clang version 23.1.7 (https://github.com/llvm/llvm-project 6532c21545b74e8dbc62183785d397da73e2442e)" # Null-terminated compiler version string
	.p2align	2, 0x0
.Ltmp9:
.Ltmp5:
	.p2align	2, 0x0
	.long	241                             # Symbol subsection for add
	.long	.Ltmp11-.Ltmp10                 # Subsection size
.Ltmp10:
	.short	.Ltmp13-.Ltmp12                 # Record length
.Ltmp12:
	.short	4423                            # Record kind: S_GPROC32_ID
	.long	0                               # PtrParent
	.long	0                               # PtrEnd
	.long	0                               # PtrNext
	.long	.Lfunc_end0-add                 # Code size
	.long	0                               # Offset after prologue
	.long	0                               # Offset before epilogue
	.long	4098                            # Function type index
	.secrel32	add                     # Function section relative address
	.secidx	add                             # Function section index
	.byte	192                             # Flags
	.asciz	"add"                           # Function name
	.p2align	2, 0x0
.Ltmp13:
	.short	.Ltmp15-.Ltmp14                 # Record length
.Ltmp14:
	.short	4114                            # Record kind: S_FRAMEPROC
	.long	16                              # FrameSize
	.long	0                               # Padding
	.long	0                               # Offset of padding
	.long	0                               # Bytes of callee saved registers
	.long	0                               # Exception handler offset
	.short	0                               # Exception handler section
	.long	90112                           # Flags (defines frame register)
	.p2align	2, 0x0
.Ltmp15:
	.short	2                               # Record length
	.short	4431                            # Record kind: S_PROC_ID_END
.Ltmp11:
	.p2align	2, 0x0
	.cv_linetable	0, add, .Lfunc_end0
	.long	241                             # Symbol subsection for main
	.long	.Ltmp17-.Ltmp16                 # Subsection size
.Ltmp16:
	.short	.Ltmp19-.Ltmp18                 # Record length
.Ltmp18:
	.short	4423                            # Record kind: S_GPROC32_ID
	.long	0                               # PtrParent
	.long	0                               # PtrEnd
	.long	0                               # PtrNext
	.long	.Lfunc_end1-main                # Code size
	.long	0                               # Offset after prologue
	.long	0                               # Offset before epilogue
	.long	4101                            # Function type index
	.secrel32	main                    # Function section relative address
	.secidx	main                            # Function section index
	.byte	192                             # Flags
	.asciz	"main"                          # Function name
	.p2align	2, 0x0
.Ltmp19:
	.short	.Ltmp21-.Ltmp20                 # Record length
.Ltmp20:
	.short	4114                            # Record kind: S_FRAMEPROC
	.long	40                              # FrameSize
	.long	0                               # Padding
	.long	0                               # Offset of padding
	.long	0                               # Bytes of callee saved registers
	.long	0                               # Exception handler offset
	.short	0                               # Exception handler section
	.long	90112                           # Flags (defines frame register)
	.p2align	2, 0x0
.Ltmp21:
	.short	2                               # Record length
	.short	4431                            # Record kind: S_PROC_ID_END
.Ltmp17:
	.p2align	2, 0x0
	.cv_linetable	1, main, .Lfunc_end1
	.cv_filechecksums                       # File index to string table offset subsection
	.cv_stringtable                         # String table
	.long	241
	.long	.Ltmp23-.Ltmp22                 # Subsection size
.Ltmp22:
	.short	.Ltmp25-.Ltmp24                 # Record length
.Ltmp24:
	.short	4428                            # Record kind: S_BUILDINFO
	.long	4107                            # LF_BUILDINFO index
	.p2align	2, 0x0
.Ltmp25:
.Ltmp23:
	.p2align	2, 0x0
	.section	.debug$T,"dr"
	.p2align	2, 0x0
	.long	4                               # Debug section magic
	# ArgList (0x1000)
	.short	0xe                             # Record length
	.short	0x1201                          # Record kind: LF_ARGLIST
	.long	0x2                             # NumArgs
	.long	0x74                            # Argument: int
	.long	0x74                            # Argument: int
	# Procedure (0x1001)
	.short	0xe                             # Record length
	.short	0x1008                          # Record kind: LF_PROCEDURE
	.long	0x74                            # ReturnType: int
	.byte	0x0                             # CallingConvention: NearC
	.byte	0x0                             # FunctionOptions
	.short	0x2                             # NumParameters
	.long	0x1000                          # ArgListType: (int, int)
	# FuncId (0x1002)
	.short	0xe                             # Record length
	.short	0x1601                          # Record kind: LF_FUNC_ID
	.long	0x0                             # ParentScope
	.long	0x1001                          # FunctionType: int (int, int)
	.asciz	"add"                           # Name
	# ArgList (0x1003)
	.short	0x6                             # Record length
	.short	0x1201                          # Record kind: LF_ARGLIST
	.long	0x0                             # NumArgs
	# Procedure (0x1004)
	.short	0xe                             # Record length
	.short	0x1008                          # Record kind: LF_PROCEDURE
	.long	0x74                            # ReturnType: int
	.byte	0x0                             # CallingConvention: NearC
	.byte	0x0                             # FunctionOptions
	.short	0x0                             # NumParameters
	.long	0x1003                          # ArgListType: ()
	# FuncId (0x1005)
	.short	0x12                            # Record length
	.short	0x1601                          # Record kind: LF_FUNC_ID
	.long	0x0                             # ParentScope
	.long	0x1004                          # FunctionType: int ()
	.asciz	"main"                          # Name
	.byte	243
	.byte	242
	.byte	241
	# StringId (0x1006)
	.short	0xa                             # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"."                             # StringData
	.byte	242
	.byte	241
	# StringId (0x1007)
	.short	0x26                            # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"tests/fixtures/sources\\math_c.c" # StringData
	# StringId (0x1008)
	.short	0xa                             # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.byte	0                               # StringData
	.byte	243
	.byte	242
	.byte	241
	# StringId (0x1009)
	.short	0x2a                            # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"C:\\Program Files\\LLVM\\bin\\clang.exe" # StringData
	# StringId (0x100A)
	.short	0x532                           # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"\"-cc1\" \"-triple\" \"x86_64-pc-windows-msvc19.33.0\" \"-O0\" \"-S\" \"-disable-free\" \"-clear-ast-before-backend\" \"-disable-llvm-verifier\" \"-discard-value-names\" \"-mrelocation-model\" \"pic\" \"-pic-level\" \"2\" \"-mframe-pointer=none\" \"-relaxed-aliasing\" \"-fmath-errno\" \"-ffp-contract=on\" \"-fno-rounding-math\" \"-mconstructor-aliases\" \"-fms-volatile\" \"-funwind-tables=2\" \"-target-cpu\" \"x86-64\" \"-mllvm\" \"-x86-asm-syntax=intel\" \"-inline-asm=intel\" \"-tune-cpu\" \"generic\" \"-gno-column-info\" \"-gcodeview\" \"-debug-info-kind=line-tables-only\" \"-fdebug-compilation-dir=.\" \"-fcoverage-compilation-dir=.\" \"-resource-dir\" \"C:\\\\Program Files\\\\LLVM\\\\lib\\\\clang\\\\23\" \"-internal-isystem\" \"C:\\\\Program Files\\\\LLVM\\\\lib\\\\clang\\\\23\\\\include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 10.0/VC/include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 9.0/VC/include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 9.0/VC/PlatformSDK/Include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 8/VC/include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 8/VC/PlatformSDK/Include\" \"-ferror-limit\" \"19\" \"-fno-use-cxa-atexit\" \"-fms-extensions\" \"-fms-compatibility\" \"-fwrapv\" \"-fms-compatibility-version=19.33\" \"-fskip-odr-check-in-gmf\" \"-fdelayed-template-parsing\" \"-faddrsig\" \"-x\" \"c\"" # StringData
	.byte	242
	.byte	241
	# BuildInfo (0x100B)
	.short	0x1a                            # Record length
	.short	0x1603                          # Record kind: LF_BUILDINFO
	.short	0x5                             # NumArgs
	.long	0x1006                          # Argument: .
	.long	0x1009                          # Argument: C:\Program Files\LLVM\bin\clang.exe
	.long	0x1007                          # Argument: tests/fixtures/sources\math_c.c
	.long	0x1008                          # Argument
	.long	0x100a                          # Argument: "-cc1" "-triple" "x86_64-pc-windows-msvc19.33.0" "-O0" "-S" "-disable-free" "-clear-ast-before-backend" "-disable-llvm-verifier" "-discard-value-names" "-mrelocation-model" "pic" "-pic-level" "2" "-mframe-pointer=none" "-relaxed-aliasing" "-fmath-errno" "-ffp-contract=on" "-fno-rounding-math" "-mconstructor-aliases" "-fms-volatile" "-funwind-tables=2" "-target-cpu" "x86-64" "-mllvm" "-x86-asm-syntax=intel" "-inline-asm=intel" "-tune-cpu" "generic" "-gno-column-info" "-gcodeview" "-debug-info-kind=line-tables-only" "-fdebug-compilation-dir=." "-fcoverage-compilation-dir=." "-resource-dir" "C:\\Program Files\\LLVM\\lib\\clang\\23" "-internal-isystem" "C:\\Program Files\\LLVM\\lib\\clang\\23\\include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 10.0/VC/include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 9.0/VC/include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 9.0/VC/PlatformSDK/Include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 8/VC/include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 8/VC/PlatformSDK/Include" "-ferror-limit" "19" "-fno-use-cxa-atexit" "-fms-extensions" "-fms-compatibility" "-fwrapv" "-fms-compatibility-version=19.33" "-fskip-odr-check-in-gmf" "-fdelayed-template-parsing" "-faddrsig" "-x" "c"
	.byte	242
	.byte	241
	.addrsig
	.addrsig_sym add
