# Synthetic OpenWrt-style rules for the principle test fixture.
# Authored for this repository; not derived from any upstream project.

__mini_rules_inc:=1

mini_empty:=
mini_space:= $(mini_empty) $(mini_empty)
mini_join=$(subst $(mini_space),,$(1))
