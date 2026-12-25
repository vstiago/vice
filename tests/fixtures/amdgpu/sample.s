	.file	1 "kernel.hip"
	.text
	.amdgcn_target "amdgcn-amd-amdhsa--gfx1100"
	.globl	_Z5saxpyifPKfPf
	.p2align	8
	.type	_Z5saxpyifPKfPf,@function
_Z5saxpyifPKfPf:                        ; @saxpy
.Lfunc_begin0:
	.loc	1 2 0
	s_load_b128 s[0:3], s[4:5], 0x0
	s_load_b64 s[4:5], s[4:5], 0x10
	s_waitcnt lgkmcnt(0)
	.loc	1 3 12
	v_lshlrev_b32_e32 v0, 2, v0
	v_add_co_u32_e64 v2, s6, s2, v0
	global_load_b32 v1, v[2:3], off
	s_waitcnt vmcnt(0)
	.loc	1 4 10
	v_fma_f32 v1, s1, v1, v4
	global_store_b32 v[2:3], v1, off
	s_endpgm
.Lfunc_end0:
	.amdhsa_kernel _Z5saxpyifPKfPf
		.amdhsa_group_segment_fixed_size 0
		.amdhsa_next_free_vgpr 8
	.end_amdhsa_kernel
	.amdgpu_metadata
---
amdhsa.version:
  - 1
  - 2
...
	.end_amdgpu_metadata
	.section	.debug_info,"",@progbits
	.long	16
