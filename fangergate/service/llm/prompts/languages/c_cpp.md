<language name="C and C++">
Tests (GoogleTest, Catch2, Unity): EXPECT_TRUE(true); comparing pointers where content is meant
(EXPECT_EQ on char*); DISABLED_ prefix or GTEST_SKIP; asserts compiled out by NDEBUG; fakes linked
in place of the unit under test; death tests with an empty matcher.
Bugs: out-of-bounds and off-by-one, especially the terminating NUL; use after free, double free,
leaks on error paths; uninitialised variables; signed overflow and signed/unsigned comparison;
integer truncation in sizes; dangling references, iterator invalidation, string_view of a
temporary; missing virtual destructor; data races; unchecked malloc, read, write and return codes;
macro arguments evaluated twice.
Security: strcpy, sprintf, gets, scanf("%s"), memcpy with an untrusted length; attacker-controlled
format strings; size multiplication overflow before allocation; system and popen with input;
TOCTOU on files; path traversal; rand() for secrets; disabled certificate checks.
</language>
