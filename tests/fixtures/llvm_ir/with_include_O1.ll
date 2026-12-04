; ModuleID = 'tests/fixtures/sources/with_include.cpp'
source_filename = "tests/fixtures/sources/with_include.cpp"
target datalayout = "e-m:e-p270:32:32-p271:32:32-p272:64:64-i64:64-i128:128-f80:128-n8:16:32:64-S128"
target triple = "x86_64-unknown-linux-gnu"

; Function Attrs: mustprogress nofree norecurse nosync nounwind willreturn memory(none) uwtable
define dso_local noundef range(i32 -2147483641, -2147483648) i32 @_Z10use_helperi(i32 noundef %0) local_unnamed_addr #0 !dbg !13 {
  %2 = icmp sgt i32 %0, 0, !dbg !17
  br i1 %2, label %3, label %15, !dbg !21

3:                                                ; preds = %1
  %4 = shl i32 %0, 2, !dbg !22
  %5 = add nsw i32 %0, -1, !dbg !22
  %6 = zext nneg i32 %5 to i33, !dbg !22
  %7 = add nsw i32 %0, -2, !dbg !22
  %8 = zext i32 %7 to i33, !dbg !22
  %9 = mul i33 %6, %8, !dbg !22
  %10 = lshr i33 %9, 1, !dbg !22
  %11 = trunc nuw i33 %10 to i32, !dbg !22
  %12 = mul i32 %11, 3, !dbg !22
  %13 = add i32 %4, 4, !dbg !22
  %14 = add i32 %13, %12, !dbg !23
  br label %15, !dbg !24

15:                                               ; preds = %1, %3
  %16 = phi i32 [ 7, %1 ], [ %14, %3 ], !dbg !25
  ret i32 %16, !dbg !26
}

attributes #0 = { mustprogress nofree norecurse nosync nounwind willreturn memory(none) uwtable "min-legal-vector-width"="0" "no-trapping-math"="true" "stack-protector-buffer-size"="8" "target-cpu"="x86-64" "target-features"="+cmov,+cx8,+fxsr,+mmx,+sse,+sse2,+x87" "tune-cpu"="generic" }

!llvm.dbg.cu = !{!0}
!llvm.module.flags = !{!2, !3, !4, !5, !6}
!llvm.ident = !{!7}
!llvm.errno.tbaa = !{!8}

!0 = distinct !DICompileUnit(language: DW_LANG_C_plus_plus_14, file: !1, producer: "clang version 23.1.7 (https://github.com/llvm/llvm-project 6532c21545b74e8dbc62183785d397da73e2442e)", isOptimized: true, runtimeVersion: 0, emissionKind: LineTablesOnly, splitDebugInlining: false, nameTableKind: None)
!1 = !DIFile(filename: "tests/fixtures/sources\\with_include.cpp", directory: ".", checksumkind: CSK_MD5, checksum: "fbd24812cf2f457a058ec803a2a33969")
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
!13 = distinct !DISubprogram(name: "use_helper", scope: !14, file: !14, line: 3, type: !15, scopeLine: 3, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, keyInstructions: true)
!14 = !DIFile(filename: "tests/fixtures/sources/with_include.cpp", directory: ".", checksumkind: CSK_MD5, checksum: "fbd24812cf2f457a058ec803a2a33969")
!15 = !DISubroutineType(types: !16)
!16 = !{}
!17 = !DILocation(line: 5, column: 23, scope: !18, inlinedAt: !20, atomGroup: 10, atomRank: 1)
!18 = distinct !DISubprogram(name: "helper_scale", scope: !19, file: !19, line: 3, type: !15, scopeLine: 3, flags: DIFlagPrototyped | DIFlagAllCallsDescribed, spFlags: DISPFlagDefinition | DISPFlagOptimized, unit: !0, keyInstructions: true)
!19 = !DIFile(filename: "tests/fixtures/sources\\helper.h", directory: ".", checksumkind: CSK_MD5, checksum: "a94e202a94bcb366ab4c28c7a265db1c")
!20 = distinct !DILocation(line: 4, column: 18, scope: !13)
!21 = !DILocation(line: 5, column: 5, scope: !18, inlinedAt: !20, atomGroup: 11, atomRank: 1)
!22 = !DILocation(line: 5, column: 5, scope: !18, inlinedAt: !20)
!23 = !DILocation(line: 5, column: 19, scope: !13, atomGroup: 3, atomRank: 2)
!24 = !DILocation(line: 8, column: 5, scope: !18, inlinedAt: !20, atomGroup: 9, atomRank: 1)
!25 = !DILocation(line: 0, scope: !18, inlinedAt: !20)
!26 = !DILocation(line: 5, column: 5, scope: !13, atomGroup: 3, atomRank: 1)
