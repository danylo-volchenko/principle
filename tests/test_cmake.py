"""compile_commands normalisation: compiler wrappers and real tool path."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from principle.ingest.cmake import (
    TranslationUnit,
    normalize_entry,
    resolve_compiler_args,
    strip_gcc_only_flags,
)


class CompilerWrapperTest(unittest.TestCase):
    def test_gcc_compile_db_is_driven_by_clang_for_ast(self) -> None:
        c = TranslationUnit("src/a.c", "/tmp", ["/usr/sbin/cc", "-O2", "-c", "src/a.c"])
        cxx = TranslationUnit("src/a.cpp", "/tmp", ["/usr/sbin/c++", "-std=gnu++17", "-c", "src/a.cpp"])
        self.assertEqual(c.clang_argv("-fsyntax-only")[0], "clang")
        self.assertEqual(cxx.clang_argv("-fsyntax-only")[0], "clang++")
        self.assertIn("-std=gnu++17", cxx.clang_argv("-fsyntax-only"))
    def test_ccache_prefix(self) -> None:
        args = resolve_compiler_args(["ccache", "clang++", "-c", "a.cpp"], "a.cpp")
        self.assertEqual(args, ["clang++", "-c", "a.cpp"])

    def test_sccache_absolute_compiler(self) -> None:
        args = resolve_compiler_args(
            ["sccache", "/usr/bin/g++", "-O2", "a.cpp"], "a.cpp"
        )
        self.assertEqual(args, ["/usr/bin/g++", "-O2", "a.cpp"])

    def test_env_and_multiple_wrappers(self) -> None:
        args = resolve_compiler_args(
            ["env", "CC=clang", "distcc", "clang++", "-std=c++17", "a.cpp"], "a.cpp"
        )
        self.assertEqual(args, ["clang++", "-std=c++17", "a.cpp"])

    def test_versioned_compiler_and_icecc(self) -> None:
        args = resolve_compiler_args(
            ["/usr/bin/icecc", "/usr/bin/clang-23", "a.c"], "a.c"
        )
        self.assertEqual(args, ["/usr/bin/clang-23", "a.c"])

    def test_fallback_keeps_remaining_args(self) -> None:
        args = resolve_compiler_args(["custom-tool", "-DX=1", "a.cpp"], "a.cpp")
        self.assertEqual(args, ["clang++", "-DX=1", "a.cpp"])

    def test_normalize_entry_command_string(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            entry = {
                "directory": tmp,
                "file": str(Path(tmp) / "a.cpp"),
                "command": "ccache clang++ -Iinc -c a.cpp -o a.o",
            }
            normalised = normalize_entry(entry, tmp)
            self.assertIsNotNone(normalised)
            self.assertEqual(normalised["arguments"][0], "clang++")
            self.assertNotIn("ccache", normalised["arguments"])

    def test_strip_gcc_only_flags_for_clang_ast(self) -> None:
        args = [
            "clang",
            "-c",
            "-O2",
            "-D__KERNEL__",
            "-I./include",
            "-mpreferred-stack-boundary=3",
            "-mindirect-branch=thunk-extern",
            "-mindirect-branch-register",
            "-fno-allow-store-data-races",
            "-fzero-init-padding-bits=all",
            "-fdiagnostics-show-context=2",
            "-fmin-function-alignment=16",
            "-fconserve-stack",
            "-fno-code-hoisting",
            "core.c",
        ]
        stripped = strip_gcc_only_flags(args)
        for flag in (
            "-mpreferred-stack-boundary=3",
            "-mindirect-branch=thunk-extern",
            "-mindirect-branch-register",
            "-fno-allow-store-data-races",
            "-fzero-init-padding-bits=all",
            "-fdiagnostics-show-context=2",
            "-fmin-function-alignment=16",
            "-fconserve-stack",
            "-fno-code-hoisting",
        ):
            self.assertNotIn(flag, stripped)
        self.assertIn("-D__KERNEL__", stripped)
        self.assertIn("-I./include", stripped)
        self.assertIn("core.c", stripped)


if __name__ == "__main__":
    unittest.main()
