	.def	@feat.00;
	.scl	3;
	.type	0;
	.endef
	.globl	@feat.00
@feat.00 = 0
	.intel_syntax noprefix
	.file	"math_cpp.cpp"
	.def	"?square@vice_demo@@YAHH@Z";
	.scl	2;
	.type	32;
	.endef
	.text
	.globl	"?square@vice_demo@@YAHH@Z"     # -- Begin function ?square@vice_demo@@YAHH@Z
	.p2align	4
"?square@vice_demo@@YAHH@Z":            # @"?square@vice_demo@@YAHH@Z"
.Lfunc_begin0:
	.cv_func_id 0
	.cv_file	1 ".\\tests\\fixtures\\sources\\math_cpp.cpp" "989D6E0D6A8758B5CFE799BFF2BB5051" 1
	.cv_loc	0 1 3 0                         # tests/fixtures/sources/math_cpp.cpp:3:0
# %bb.0:
	.cv_loc	0 1 4 0                         # tests/fixtures/sources/math_cpp.cpp:4:0
	mov	eax, ecx
.Ltmp0:
	imul	eax, ecx
	ret
.Ltmp1:
.Lfunc_end0:
                                        # -- End function
	.def	"?compute@vice_demo@@YAHHH@Z";
	.scl	2;
	.type	32;
	.endef
	.globl	"?compute@vice_demo@@YAHHH@Z"   # -- Begin function ?compute@vice_demo@@YAHHH@Z
	.p2align	4
"?compute@vice_demo@@YAHHH@Z":          # @"?compute@vice_demo@@YAHHH@Z"
.Lfunc_begin1:
	.cv_func_id 1
# %bb.0:
	.cv_loc	1 1 8 0                         # tests/fixtures/sources/math_cpp.cpp:8:0
	mov	r8d, ecx
	imul	r8d, ecx
	add	r8d, edx
	mov	eax, edx
	imul	eax, edx
	sub	eax, ecx
	cmp	ecx, edx
	cmovg	eax, r8d
	.cv_loc	1 1 12 0                        # tests/fixtures/sources/math_cpp.cpp:12:0
	ret
.Ltmp2:
.Lfunc_end1:
                                        # -- End function
	.section	.debug$S,"dr"
	.p2align	2, 0x0
	.long	4                               # Debug section magic
	.long	241
	.long	.Ltmp4-.Ltmp3                   # Subsection size
.Ltmp3:
	.short	.Ltmp6-.Ltmp5                   # Record length
.Ltmp5:
	.short	4353                            # Record kind: S_OBJNAME
	.long	0                               # Signature
	.byte	0                               # Object name
	.p2align	2, 0x0
.Ltmp6:
	.short	.Ltmp8-.Ltmp7                   # Record length
.Ltmp7:
	.short	4412                            # Record kind: S_COMPILE3
	.long	1                               # Flags and language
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
.Ltmp8:
.Ltmp4:
	.p2align	2, 0x0
	.long	241                             # Symbol subsection for vice_demo::square
	.long	.Ltmp10-.Ltmp9                  # Subsection size
.Ltmp9:
	.short	.Ltmp12-.Ltmp11                 # Record length
.Ltmp11:
	.short	4423                            # Record kind: S_GPROC32_ID
	.long	0                               # PtrParent
	.long	0                               # PtrEnd
	.long	0                               # PtrNext
	.long	.Lfunc_end0-"?square@vice_demo@@YAHH@Z" # Code size
	.long	0                               # Offset after prologue
	.long	0                               # Offset before epilogue
	.long	4099                            # Function type index
	.secrel32	"?square@vice_demo@@YAHH@Z" # Function section relative address
	.secidx	"?square@vice_demo@@YAHH@Z"     # Function section index
	.byte	128                             # Flags
	.asciz	"vice_demo::square"             # Function name
	.p2align	2, 0x0
.Ltmp12:
	.short	.Ltmp14-.Ltmp13                 # Record length
.Ltmp13:
	.short	4114                            # Record kind: S_FRAMEPROC
	.long	0                               # FrameSize
	.long	0                               # Padding
	.long	0                               # Offset of padding
	.long	0                               # Bytes of callee saved registers
	.long	0                               # Exception handler offset
	.short	0                               # Exception handler section
	.long	1056768                         # Flags (defines frame register)
	.p2align	2, 0x0
.Ltmp14:
	.short	2                               # Record length
	.short	4431                            # Record kind: S_PROC_ID_END
.Ltmp10:
	.p2align	2, 0x0
	.cv_linetable	0, "?square@vice_demo@@YAHH@Z", .Lfunc_end0
	.long	241                             # Symbol subsection for vice_demo::compute
	.long	.Ltmp16-.Ltmp15                 # Subsection size
.Ltmp15:
	.short	.Ltmp18-.Ltmp17                 # Record length
.Ltmp17:
	.short	4423                            # Record kind: S_GPROC32_ID
	.long	0                               # PtrParent
	.long	0                               # PtrEnd
	.long	0                               # PtrNext
	.long	.Lfunc_end1-"?compute@vice_demo@@YAHHH@Z" # Code size
	.long	0                               # Offset after prologue
	.long	0                               # Offset before epilogue
	.long	4102                            # Function type index
	.secrel32	"?compute@vice_demo@@YAHHH@Z" # Function section relative address
	.secidx	"?compute@vice_demo@@YAHHH@Z"   # Function section index
	.byte	128                             # Flags
	.asciz	"vice_demo::compute"            # Function name
	.p2align	2, 0x0
.Ltmp18:
	.short	.Ltmp20-.Ltmp19                 # Record length
.Ltmp19:
	.short	4114                            # Record kind: S_FRAMEPROC
	.long	0                               # FrameSize
	.long	0                               # Padding
	.long	0                               # Offset of padding
	.long	0                               # Bytes of callee saved registers
	.long	0                               # Exception handler offset
	.short	0                               # Exception handler section
	.long	1056768                         # Flags (defines frame register)
	.p2align	2, 0x0
.Ltmp20:
	.short	2                               # Record length
	.short	4431                            # Record kind: S_PROC_ID_END
.Ltmp16:
	.p2align	2, 0x0
	.cv_linetable	1, "?compute@vice_demo@@YAHHH@Z", .Lfunc_end1
	.cv_filechecksums                       # File index to string table offset subsection
	.cv_stringtable                         # String table
	.long	241
	.long	.Ltmp22-.Ltmp21                 # Subsection size
.Ltmp21:
	.short	.Ltmp24-.Ltmp23                 # Record length
.Ltmp23:
	.short	4428                            # Record kind: S_BUILDINFO
	.long	4108                            # LF_BUILDINFO index
	.p2align	2, 0x0
.Ltmp24:
.Ltmp22:
	.p2align	2, 0x0
	.section	.debug$T,"dr"
	.p2align	2, 0x0
	.long	4                               # Debug section magic
	# StringId (0x1000)
	.short	0x12                            # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"vice_demo"                     # StringData
	.byte	242
	.byte	241
	# ArgList (0x1001)
	.short	0xa                             # Record length
	.short	0x1201                          # Record kind: LF_ARGLIST
	.long	0x1                             # NumArgs
	.long	0x74                            # Argument: int
	# Procedure (0x1002)
	.short	0xe                             # Record length
	.short	0x1008                          # Record kind: LF_PROCEDURE
	.long	0x74                            # ReturnType: int
	.byte	0x0                             # CallingConvention: NearC
	.byte	0x0                             # FunctionOptions
	.short	0x1                             # NumParameters
	.long	0x1001                          # ArgListType: (int)
	# FuncId (0x1003)
	.short	0x12                            # Record length
	.short	0x1601                          # Record kind: LF_FUNC_ID
	.long	0x1000                          # ParentScope: vice_demo
	.long	0x1002                          # FunctionType: int (int)
	.asciz	"square"                        # Name
	.byte	241
	# ArgList (0x1004)
	.short	0xe                             # Record length
	.short	0x1201                          # Record kind: LF_ARGLIST
	.long	0x2                             # NumArgs
	.long	0x74                            # Argument: int
	.long	0x74                            # Argument: int
	# Procedure (0x1005)
	.short	0xe                             # Record length
	.short	0x1008                          # Record kind: LF_PROCEDURE
	.long	0x74                            # ReturnType: int
	.byte	0x0                             # CallingConvention: NearC
	.byte	0x0                             # FunctionOptions
	.short	0x2                             # NumParameters
	.long	0x1004                          # ArgListType: (int, int)
	# FuncId (0x1006)
	.short	0x12                            # Record length
	.short	0x1601                          # Record kind: LF_FUNC_ID
	.long	0x1000                          # ParentScope: vice_demo
	.long	0x1005                          # FunctionType: int (int, int)
	.asciz	"compute"                       # Name
	# StringId (0x1007)
	.short	0xa                             # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"."                             # StringData
	.byte	242
	.byte	241
	# StringId (0x1008)
	.short	0x2a                            # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"tests/fixtures/sources\\math_cpp.cpp" # StringData
	# StringId (0x1009)
	.short	0xa                             # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.byte	0                               # StringData
	.byte	243
	.byte	242
	.byte	241
	# StringId (0x100A)
	.short	0x2a                            # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"C:\\Program Files\\LLVM\\bin\\clang.exe" # StringData
	# StringId (0x100B)
	.short	0x59a                           # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"\"-cc1\" \"-triple\" \"x86_64-pc-windows-msvc19.33.0\" \"-O2\" \"-S\" \"-disable-free\" \"-clear-ast-before-backend\" \"-disable-llvm-verifier\" \"-discard-value-names\" \"-mrelocation-model\" \"pic\" \"-pic-level\" \"2\" \"-mframe-pointer=none\" \"-relaxed-aliasing\" \"-fmath-errno\" \"-ffp-contract=on\" \"-fno-rounding-math\" \"-mconstructor-aliases\" \"-fms-volatile\" \"-funwind-tables=2\" \"-target-cpu\" \"x86-64\" \"-mllvm\" \"-x86-asm-syntax=intel\" \"-inline-asm=intel\" \"-tune-cpu\" \"generic\" \"-gno-column-info\" \"-gcodeview\" \"-debug-info-kind=line-tables-only\" \"-fdebug-compilation-dir=.\" \"-fcoverage-compilation-dir=.\" \"-resource-dir\" \"C:\\\\Program Files\\\\LLVM\\\\lib\\\\clang\\\\23\" \"-internal-isystem\" \"C:\\\\Program Files\\\\LLVM\\\\lib\\\\clang\\\\23\\\\include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 10.0/VC/include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 9.0/VC/include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 9.0/VC/PlatformSDK/Include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 8/VC/include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 8/VC/PlatformSDK/Include\" \"-fdeprecated-macro\" \"-ferror-limit\" \"19\" \"-fno-use-cxa-atexit\" \"-fms-extensions\" \"-fms-compatibility\" \"-fwrapv\" \"-fms-compatibility-version=19.33\" \"-std=c++14\" \"-fskip-odr-check-in-gmf\" \"-fdelayed-template-parsing\" \"-fcxx-exceptions\" \"-fexceptions\" \"-vectorize-loops\" \"-vectorize-slp\" \"-faddrsig\" \"-x\" \"c++\"" # StringData
	# BuildInfo (0x100C)
	.short	0x1a                            # Record length
	.short	0x1603                          # Record kind: LF_BUILDINFO
	.short	0x5                             # NumArgs
	.long	0x1007                          # Argument: .
	.long	0x100a                          # Argument: C:\Program Files\LLVM\bin\clang.exe
	.long	0x1008                          # Argument: tests/fixtures/sources\math_cpp.cpp
	.long	0x1009                          # Argument
	.long	0x100b                          # Argument: "-cc1" "-triple" "x86_64-pc-windows-msvc19.33.0" "-O2" "-S" "-disable-free" "-clear-ast-before-backend" "-disable-llvm-verifier" "-discard-value-names" "-mrelocation-model" "pic" "-pic-level" "2" "-mframe-pointer=none" "-relaxed-aliasing" "-fmath-errno" "-ffp-contract=on" "-fno-rounding-math" "-mconstructor-aliases" "-fms-volatile" "-funwind-tables=2" "-target-cpu" "x86-64" "-mllvm" "-x86-asm-syntax=intel" "-inline-asm=intel" "-tune-cpu" "generic" "-gno-column-info" "-gcodeview" "-debug-info-kind=line-tables-only" "-fdebug-compilation-dir=." "-fcoverage-compilation-dir=." "-resource-dir" "C:\\Program Files\\LLVM\\lib\\clang\\23" "-internal-isystem" "C:\\Program Files\\LLVM\\lib\\clang\\23\\include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 10.0/VC/include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 9.0/VC/include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 9.0/VC/PlatformSDK/Include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 8/VC/include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 8/VC/PlatformSDK/Include" "-fdeprecated-macro" "-ferror-limit" "19" "-fno-use-cxa-atexit" "-fms-extensions" "-fms-compatibility" "-fwrapv" "-fms-compatibility-version=19.33" "-std=c++14" "-fskip-odr-check-in-gmf" "-fdelayed-template-parsing" "-fcxx-exceptions" "-fexceptions" "-vectorize-loops" "-vectorize-slp" "-faddrsig" "-x" "c++"
	.byte	242
	.byte	241
	.addrsig
