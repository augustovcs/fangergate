<language name="PHP">
Tests (PHPUnit, Pest): assertTrue(true); assertEquals where loose comparison hides a type or value
change; mocks of the class under test; willReturn of the asserted value; markTestSkipped or
markTestIncomplete; expectException for the base Exception.
Bugs: "==" type juggling and in_array without strict; empty() and "0"; undefined index and null
access; by-reference foreach leaving the last element aliased; float money; integer conversion of
strings; missing transaction; suppressed errors with "@"; exit paths that skip cleanup.
Security: SQL concatenation and raw query builders; exec, shell_exec, system, backticks; eval,
unserialize on input; include/require with input; unescaped echo and Blade {!! !!}; 
move_uploaded_file trusting name or type; missing CSRF, middleware, policy or nonce check; mass assignment with
empty $guarded; md5/sha1 for passwords; curl verification off; path traversal; open redirect.
</language>
