<language name="Go">
Tests (testing, testify): t.Skip; checks that log with t.Log instead of failing; table cases never
iterated; comparing got with got; mocks whose return is what is asserted; require called from a
goroutine; parallel subtests capturing shared variables.
Bugs: ignored or shadowed err (":=" inside if or for hiding the outer one); nil map write; nil
pointer through a typed nil interface; slice aliasing after append; defer inside loops; unclosed
response bodies, rows and files; goroutine leaks and unbuffered channels without receiver; data
races on maps; context not propagated or cancel dropped; integer overflow and truncating
conversions; range over string yields runes.
Security: fmt.Sprintf into SQL; exec.Command with "sh -c"; filepath.Join with ".." input and no
containment check; zip slip; text/template for HTML; InsecureSkipVerify; math/rand for secrets;
non-constant-time secret comparison; handlers registered without the auth middleware; unbounded
reads of request bodies (no http.MaxBytesReader); SSRF.
</language>
