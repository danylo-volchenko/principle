"""Streaming parser for clang ``-ast-dump=json`` output.

Clang's JSON AST for a single translation unit can be hundreds of MB (the
Linux kernel regularly produces >1 GB per file) because every declaration in
every included header is inlined, each with full location/range detail. Loading
that document with ``json.loads`` materializes the whole tree as Python objects
(>10x the byte size) and exhausts memory.

This module instead walks the byte stream without ever holding the full document.
The top-level shape of ``-ast-dump=json`` is a single ``TranslationUnitDecl``
object whose only interesting child is its ``"inner"`` array of declarations.
We stream that array, yielding each top-level declaration as a decoded ``dict``
one at a time. The caller can then process each declaration and drop it before
the next is materialized, keeping memory proportional to the largest single
declaration rather than the whole file.

The document is read through an ``mmap`` so the 1 GB+ file is never read into
memory either; the OS pages it in and out as we scan.
"""

from __future__ import annotations

import json
import mmap
from typing import Any, Iterator

# Bytes that terminate a bare JSON literal (number / true / false / null).
_WS = b" \t\n\r"
_DELIMS = b",]}" + _WS


def _skip_ws(data: Any, i: int) -> int:
    n = len(data)
    while i < n and data[i] in _WS:
        i += 1
    return i


def _parse_string(data: Any, i: int) -> tuple[str, int]:
    """Parse a JSON string starting at ``data[i] == b'"'``; return (decoded, end).

    A backslash always escapes the next character in JSON, so skipping two
    bytes on a backslash is safe even for ``\\uXXXX`` escapes (the four hex
    digits contain no quote or backslash).
    """

    start = i
    i += 1
    n = len(data)
    while i < n:
        c = data[i]
        if c == 0x5C:  # backslash
            i += 2
        elif c == 0x22:  # quote
            return data[start + 1 : i].decode("utf-8"), i + 1
        else:
            i += 1
    raise ValueError("unterminated string in JSON")


def _skip_balanced(data: Any, i: int, open_c: int, close_c: int) -> int:
    """Skip a balanced ``{...}`` or ``[...]`` value; return index just past it."""

    stack: list[int] = [close_c]
    i += 1  # consume open_c
    n = len(data)
    while i < n and stack:
        c = data[i]
        if c == 0x22:  # quote
            _, i = _parse_string(data, i)
            continue
        if c == 0x7B:  # {
            stack.append(0x7D)
        elif c == 0x5B:  # [
            stack.append(0x5D)
        elif c in (0x7D, 0x5D):  # } or ]
            if c != stack[-1]:
                raise ValueError("mismatched JSON delimiter")
            stack.pop()
        i += 1
    if stack:
        raise ValueError("unterminated JSON value")
    return i


def _skip_value(data: Any, i: int) -> int:
    c = data[i]
    if c == 0x22:
        _, i = _parse_string(data, i)
        return i
    if c == 0x7B:
        return _skip_balanced(data, i, 0x7B, 0x7D)
    if c == 0x5B:
        return _skip_balanced(data, i, 0x5B, 0x5D)
    n = len(data)
    while i < n and data[i] not in _DELIMS:
        i += 1
    return i


def _parse_value(data: Any, i: int) -> tuple[Any, int]:
    end = _skip_value(data, i)
    return json.loads(bytes(data[i:end])), end


def _iter_ast_roots(data: Any) -> Iterator[dict]:
    n = len(data)
    i = _skip_ws(data, 0)
    if i >= n or data[i] != 0x7B:
        raise ValueError("AST JSON is not an object")
    i += 1
    found_inner = False
    while True:
        i = _skip_ws(data, i)
        if i >= n:
            raise ValueError("unterminated AST object")
        if data[i] == 0x7D:  # }
            break
        if data[i] != 0x22:
            raise ValueError("expected object key")
        key, i = _parse_string(data, i)
        i = _skip_ws(data, i)
        if i >= n or data[i] != 0x3A:  # :
            raise ValueError("expected ':' after key")
        i += 1
        i = _skip_ws(data, i)
        if key == "inner" and data[i] == 0x5B:  # [
            found_inner = True
            i += 1
            while True:
                i = _skip_ws(data, i)
                if data[i] == 0x5D:  # ]
                    i += 1
                    break
                value, i = _parse_value(data, i)
                yield value
                i = _skip_ws(data, i)
                if data[i] == 0x2C:  # ,
                    i += 1
        else:
            i = _skip_value(data, i)
        i = _skip_ws(data, i)
        if data[i] == 0x2C:  # ,
            i += 1

    if not found_inner:
        # Not a clang TranslationUnitDecl (or an unexpected shape): fall back to
        # yielding the whole document so callers still see a single value.
        doc = json.loads(bytes(data))
        if isinstance(doc, dict):
            yield doc


def iter_ast_roots(fp: Any) -> Iterator[dict]:
    """Yield each top-level declaration from clang ``-ast-dump=json`` output.

    ``fp`` is a binary file object positioned at the start of the JSON document.
    """

    mm = mmap.mmap(fp.fileno(), 0, access=mmap.ACCESS_READ)
    try:
        yield from _iter_ast_roots(mm)
    finally:
        mm.close()
