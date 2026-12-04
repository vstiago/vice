; ModuleID = 'tests/fixtures/sources/math_cpp.cpp'
source_filename = "tests/fixtures/sources/math_cpp.cpp"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128"
target triple = "x86_64-unknown-linux-gnu"

; Function Attrs: mustprogress nofree norecurse nosync nounwind willreturn memory(none) uwtable
define dso_local noundef i32 @_ZN9vice_demo6squareEi(i32 noundef %0) local_unnamed_addr #0 !dbg !13 {
  %2 = mul nsw i32 %0, %0, !dbg !17
  ret i32 %2, !dbg !18
}

; Function Attrs: mustprogress nofree norecurse nosync nounwind willreturn memory(none) uwtable
define dso_local noundef i32 @_ZN9vice_demo7computeEii(i32 noundef %0, i32 noundef %1) local_unnamed_addr #0 !dbg !19 {
  %3 = icmp sgt i32 %0, %1, !dbg !20
  %4 = mul nsw i32 %0, %0, !dbg !21
  %5 = add nsw i32 %4, %1, !dbg !21
  %6 = mul nsw i32 %1, %1, !dbg !21
  %7 = sub nsw i32 %6, %0, !dbg !21
  %8 = select i1 %3, i32 %5, i32 %7, !dbg !21
  ret i32 %8, !dbg !22
}

attributes #0 = { mustprogress nofree norecurse nosync nounwind willreturn memory(none) uwtable "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+cmov,+cx8,+fxsr,+mmx,+sse,+sse2,+x87" "tune-cpu"="generic" }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6}
!llvm.ident = !{!7}
!llvm.errno.tbaa = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "clang version 23.1.7 (https://github.com/llvm/llvm-project 6532c21545b74e8dbc62183785d397da73e2442e)", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "tests/fixtures/sources\\math_cpp.cpp", directory: ".", checksumkind: CSK_MD5, checksum: "989d6e0d6a8758b5cfe799bff2bb5051")
!2 = !{i32 7, !"Dwarf Version", i32 5}
!3 = !{i32 2, !"Debug Info Version", i32 3}
!4 = !{i32 8, !"PIC Level", i32 2}
!5 = !{i32 7, !"PIE Level", i32 2}
!6 = !{i32 7, !"uwtable", i32 2}
!7 = !{!"clang version 23.1.7 (https://github.com/llvm/llvm-project 6532c21545b74e8dbc62183785d397da73e2442e)"}
!8 = !{!9, !10, i64 0}
!9 = !{!"__libc_errno", !10, i64 0}
!10 = !{!"int", !11, i64 0}
!11 = !{!"omnipotent char", !12, i64 0}
!12 = !{!"Simple C++ TBAA"}
!13 = distinct !DISubprogram(name: "square", scope: !14, file: !14, line: 3, type: !15, scopeLine: 3, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, keyInstructions: true)
!14 = !DIFile(filename: "tests/fixtures/sources/math_cpp.cpp", directory: ".", checksumkind: CSK_MD5, checksum: "989d6e0d6a8758b5cfe799bff2bb5051")
!15 = !DISubroutineType(types: !16)
!16 = !{}
!17 = !DILocation(line: 4, column: 14, scope: !13, atomGroup: 1, atomRank: 2)
!18 = !DILocation(line: 4, column: 5, scope: !13, atomGroup: 1, atomRank: 1)
!19 = distinct !DISubprogram(name: "compute", scope: !14, file: !14, line: 7, type: !15, scopeLine: 7, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, keyInstructions: true)
!20 = !DILocation(line: 8, column: 11, scope: !19, atomGroup: 1, atomRank: 2)
!21 = !DILocation(line: 8, column: 11, scope: !19, atomGroup: 1, atomRank: 1)
!22 = !DILocation(line: 12, column: 1, scope: !19, atomGroup: 4, atomRank: 1)
