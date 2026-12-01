# Deviations and caveats

Iterations 1-2 (graph core, CMake discovery, Clang AST, includes, CLI subset).
`docs/POC-PLAN.md` was not present in the repository at implementation time;
`SPEC.md` was treated as the sole authoritative contract.

1. **Global-scope qname spelling.** SPEC section 2 shows both `core:Config` and
   `core:::core_add`. Type-like symbols (class, struct, union, enum,
   enum_member, typedef, namespace, template_class) at global scope use
   `<repo>:<name>`; everything else uses the literal
   `<repo>:<scope>::<name>` formula, which yields `<repo>:::<name>` for an
   empty scope. Scoped symbols always use `<repo>:<scope>::<name>`.
2. **Declaration/definition merging.** Clang emits one node per declaration,
   while the id formula includes the file. For external-linkage symbols the
   ingester keeps one canonical node per `(repo, qname)` (definition preferred,
   then smallest file) and rewrites edges to it. Internal-linkage symbols are
   already unique because `#<relpath>` is part of the qname. Stored node ids
   still follow the SPEC formula.
3. **Location reconstruction.** Clang JSON omits `file`/`line` when they match
   the previously emitted location, and expression nodes usually have a null
   `loc`. The ingester tracks the running file and derives missing line numbers
   from `range.begin.offset` against the file bytes.
4. **INSTANTIATES is best-effort.** Explicit template instantiations are not
   consistently exposed as addressable nodes in clang 23 JSON. Edges are added
   when a referenced/specialised declaration name matches a template symbol
   parsed in the same TU; no separate instantiation nodes are created.
5. **Generated-file detection.** Files under a path component equal to
   `.principle` or starting with `build` are marked `generated=true`. The
   fixture deliberately places the generated library build dir under the `gen`
   repo root so repo attribution (not the app build root) owns generated.cpp/h.
   `--abi`, OpenWrt, Bazel, Bitbake, MCP, LSP and HTTP are intentionally out of
   scope for this task.
