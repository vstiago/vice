	.def	@feat.00;
	.scl	3;
	.type	0;
	.endef
	.globl	@feat.00
@feat.00 = 0
	.intel_syntax noprefix
	.file	"with_include.cpp"
	.def	"?use_helper@@YAHH@Z";
	.scl	2;
	.type	32;
	.endef
	.text
	.globl	"?use_helper@@YAHH@Z"           # -- Begin function ?use_helper@@YAHH@Z
	.p2align	4
"?use_helper@@YAHH@Z":                  # @"?use_helper@@YAHH@Z"
.Lfunc_begin0:
	.cv_func_id 0
	.cv_file	1 ".\\tests\\fixtures\\sources\\with_include.cpp" "FBD24812CF2F457A058EC803A2A33969" 1
	.cv_loc	0 1 3 0                         # tests/fixtures/sources/with_include.cpp:3:0
# %bb.0:
	.cv_file	2 ".\\tests\\fixtures\\sources\\helper.h" "A94E202A94BCB366AB4C28C7A265DB1C" 1
	.cv_inline_site_id 1 within 0 inlined_at 1 4 0
	.cv_loc	1 2 5 0                         # tests/fixtures/sources\helper.h:5:0
                                        # kill: def $ecx killed $ecx def $rcx
	test	ecx, ecx
	jle	.LBB0_1
# %bb.2:
	lea	eax, [rcx - 1]
	lea	edx, [rcx - 2]
	imul	rdx, rax
	shr	rdx
	lea	eax, [rdx + 2*rdx]
.Ltmp0:
	.cv_loc	0 1 5 0                         # tests/fixtures/sources/with_include.cpp:5:0
	lea	eax, [rax + 4*rcx]
	add	eax, 4
	ret
.LBB0_1:
	mov	eax, 7
	ret
.Ltmp1:
.Lfunc_end0:
                                        # -- End function
	.section	.debug$S,"dr"
	.p2align	2, 0x0
	.long	4                               # Debug section magic
	.long	241
	.long	.Ltmp3-.Ltmp2                   # Subsection size
.Ltmp2:
	.short	.Ltmp5-.Ltmp4                   # Record length
.Ltmp4:
	.short	4353                            # Record kind: S_OBJNAME
	.long	0                               # Signature
	.byte	0                               # Object name
	.p2align	2, 0x0
.Ltmp5:
	.short	.Ltmp7-.Ltmp6                   # Record length
.Ltmp6:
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
.Ltmp7:
.Ltmp3:
	.p2align	2, 0x0
	.long	246                             # Inlinee lines subsection
	.long	.Ltmp9-.Ltmp8                   # Subsection size
.Ltmp8:
	.long	0                               # Inlinee lines signature

                                        # Inlined function helper_scale starts at tests/fixtures/sources\helper.h:3
	.long	4098                            # Type index of inlined function
	.cv_filechecksumoffset	2               # Offset into filechecksum table
	.long	3                               # Starting line number
.Ltmp9:
	.p2align	2, 0x0
	.long	241                             # Symbol subsection for use_helper
	.long	.Ltmp11-.Ltmp10                 # Subsection size
.Ltmp10:
	.short	.Ltmp13-.Ltmp12                 # Record length
.Ltmp12:
	.short	4423                            # Record kind: S_GPROC32_ID
	.long	0                               # PtrParent
	.long	0                               # PtrEnd
	.long	0                               # PtrNext
	.long	.Lfunc_end0-"?use_helper@@YAHH@Z" # Code size
	.long	0                               # Offset after prologue
	.long	0                               # Offset before epilogue
	.long	4099                            # Function type index
	.secrel32	"?use_helper@@YAHH@Z"   # Function section relative address
	.secidx	"?use_helper@@YAHH@Z"           # Function section index
	.byte	128                             # Flags
	.asciz	"use_helper"                    # Function name
	.p2align	2, 0x0
.Ltmp13:
	.short	.Ltmp15-.Ltmp14                 # Record length
.Ltmp14:
	.short	4114                            # Record kind: S_FRAMEPROC
	.long	0                               # FrameSize
	.long	0                               # Padding
	.long	0                               # Offset of padding
	.long	0                               # Bytes of callee saved registers
	.long	0                               # Exception handler offset
	.short	0                               # Exception handler section
	.long	1056768                         # Flags (defines frame register)
	.p2align	2, 0x0
.Ltmp15:
	.short	.Ltmp17-.Ltmp16                 # Record length
.Ltmp16:
	.short	4456                            # Record kind: S_INLINEES
	.long	1                               # Count
	.long	4098                            # Inlinee
	.p2align	2, 0x0
.Ltmp17:
	.short	.Ltmp19-.Ltmp18                 # Record length
.Ltmp18:
	.short	4429                            # Record kind: S_INLINESITE
	.long	0                               # PtrParent
	.long	0                               # PtrEnd
	.long	4098                            # Inlinee type index
	.cv_inline_linetable	1 2 3 .Lfunc_begin0 .Lfunc_end0
	.p2align	2, 0x0
.Ltmp19:
	.short	2                               # Record length
	.short	4430                            # Record kind: S_INLINESITE_END
	.short	2                               # Record length
	.short	4431                            # Record kind: S_PROC_ID_END
.Ltmp11:
	.p2align	2, 0x0
	.cv_linetable	0, "?use_helper@@YAHH@Z", .Lfunc_end0
	.cv_filechecksums                       # File index to string table offset subsection
	.cv_stringtable                         # String table
	.long	241
	.long	.Ltmp21-.Ltmp20                 # Subsection size
.Ltmp20:
	.short	.Ltmp23-.Ltmp22                 # Record length
.Ltmp22:
	.short	4428                            # Record kind: S_BUILDINFO
	.long	4105                            # LF_BUILDINFO index
	.p2align	2, 0x0
.Ltmp23:
.Ltmp21:
	.p2align	2, 0x0
	.section	.debug$T,"dr"
	.p2align	2, 0x0
	.long	4                               # Debug section magic
	# ArgList (0x1000)
	.short	0xa                             # Record length
	.short	0x1201                          # Record kind: LF_ARGLIST
	.long	0x1                             # NumArgs
	.long	0x74                            # Argument: int
	# Procedure (0x1001)
	.short	0xe                             # Record length
	.short	0x1008                          # Record kind: LF_PROCEDURE
	.long	0x74                            # ReturnType: int
	.byte	0x0                             # CallingConvention: NearC
	.byte	0x0                             # FunctionOptions
	.short	0x1                             # NumParameters
	.long	0x1000                          # ArgListType: (int)
	# FuncId (0x1002)
	.short	0x1a                            # Record length
	.short	0x1601                          # Record kind: LF_FUNC_ID
	.long	0x0                             # ParentScope
	.long	0x1001                          # FunctionType: int (int)
	.asciz	"helper_scale"                  # Name
	.byte	243
	.byte	242
	.byte	241
	# FuncId (0x1003)
	.short	0x16                            # Record length
	.short	0x1601                          # Record kind: LF_FUNC_ID
	.long	0x0                             # ParentScope
	.long	0x1001                          # FunctionType: int (int)
	.asciz	"use_helper"                    # Name
	.byte	241
	# StringId (0x1004)
	.short	0xa                             # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"."                             # StringData
	.byte	242
	.byte	241
	# StringId (0x1005)
	.short	0x2e                            # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"tests/fixtures/sources\\with_include.cpp" # StringData
	# StringId (0x1006)
	.short	0xa                             # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.byte	0                               # StringData
	.byte	243
	.byte	242
	.byte	241
	# StringId (0x1007)
	.short	0x2a                            # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"C:\\Program Files\\LLVM\\bin\\clang.exe" # StringData
	# StringId (0x1008)
	.short	0x59a                           # Record length
	.short	0x1605                          # Record kind: LF_STRING_ID
	.long	0x0                             # Id
	.asciz	"\"-cc1\" \"-triple\" \"x86_64-pc-windows-msvc19.33.0\" \"-O2\" \"-S\" \"-disable-free\" \"-clear-ast-before-backend\" \"-disable-llvm-verifier\" \"-discard-value-names\" \"-mrelocation-model\" \"pic\" \"-pic-level\" \"2\" \"-mframe-pointer=none\" \"-relaxed-aliasing\" \"-fmath-errno\" \"-ffp-contract=on\" \"-fno-rounding-math\" \"-mconstructor-aliases\" \"-fms-volatile\" \"-funwind-tables=2\" \"-target-cpu\" \"x86-64\" \"-mllvm\" \"-x86-asm-syntax=intel\" \"-inline-asm=intel\" \"-tune-cpu\" \"generic\" \"-gno-column-info\" \"-gcodeview\" \"-debug-info-kind=line-tables-only\" \"-fdebug-compilation-dir=.\" \"-fcoverage-compilation-dir=.\" \"-resource-dir\" \"C:\\\\Program Files\\\\LLVM\\\\lib\\\\clang\\\\23\" \"-internal-isystem\" \"C:\\\\Program Files\\\\LLVM\\\\lib\\\\clang\\\\23\\\\include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 10.0/VC/include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 9.0/VC/include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 9.0/VC/PlatformSDK/Include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 8/VC/include\" \"-internal-isystem\" \"C:/Program Files/Microsoft Visual Studio 8/VC/PlatformSDK/Include\" \"-fdeprecated-macro\" \"-ferror-limit\" \"19\" \"-fno-use-cxa-atexit\" \"-fms-extensions\" \"-fms-compatibility\" \"-fwrapv\" \"-fms-compatibility-version=19.33\" \"-std=c++14\" \"-fskip-odr-check-in-gmf\" \"-fdelayed-template-parsing\" \"-fcxx-exceptions\" \"-fexceptions\" \"-vectorize-loops\" \"-vectorize-slp\" \"-faddrsig\" \"-x\" \"c++\"" # StringData
	# BuildInfo (0x1009)
	.short	0x1a                            # Record length
	.short	0x1603                          # Record kind: LF_BUILDINFO
	.short	0x5                             # NumArgs
	.long	0x1004                          # Argument: .
	.long	0x1007                          # Argument: C:\Program Files\LLVM\bin\clang.exe
	.long	0x1005                          # Argument: tests/fixtures/sources\with_include.cpp
	.long	0x1006                          # Argument
	.long	0x1008                          # Argument: "-cc1" "-triple" "x86_64-pc-windows-msvc19.33.0" "-O2" "-S" "-disable-free" "-clear-ast-before-backend" "-disable-llvm-verifier" "-discard-value-names" "-mrelocation-model" "pic" "-pic-level" "2" "-mframe-pointer=none" "-relaxed-aliasing" "-fmath-errno" "-ffp-contract=on" "-fno-rounding-math" "-mconstructor-aliases" "-fms-volatile" "-funwind-tables=2" "-target-cpu" "x86-64" "-mllvm" "-x86-asm-syntax=intel" "-inline-asm=intel" "-tune-cpu" "generic" "-gno-column-info" "-gcodeview" "-debug-info-kind=line-tables-only" "-fdebug-compilation-dir=." "-fcoverage-compilation-dir=." "-resource-dir" "C:\\Program Files\\LLVM\\lib\\clang\\23" "-internal-isystem" "C:\\Program Files\\LLVM\\lib\\clang\\23\\include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 10.0/VC/include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 9.0/VC/include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 9.0/VC/PlatformSDK/Include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 8/VC/include" "-internal-isystem" "C:/Program Files/Microsoft Visual Studio 8/VC/PlatformSDK/Include" "-fdeprecated-macro" "-ferror-limit" "19" "-fno-use-cxa-atexit" "-fms-extensions" "-fms-compatibility" "-fwrapv" "-fms-compatibility-version=19.33" "-std=c++14" "-fskip-odr-check-in-gmf" "-fdelayed-template-parsing" "-fcxx-exceptions" "-fexceptions" "-vectorize-loops" "-vectorize-slp" "-faddrsig" "-x" "c++"
	.byte	242
	.byte	241
	.addrsig
