<language name="Python">
Tests (pytest, unittest): "assert x" on a non-empty tuple or on "assert (a, msg)" always passes;
MagicMock returns truthy mocks for any attribute, and misspelled assert_called typos pass silently
on mocks without autospec; patch() on the name the test calls neutralises it; pytest.raises around
several statements, or with Exception, accepts unrelated failures; approx with a huge tolerance;
parametrize ids hiding changed expected values; async tests that are never awaited.
Bugs: mutable default arguments; late-binding closures in loops; "is" for value comparison; "or"
used as default where 0, "" or False are valid; generator consumed twice; naive and aware datetime
mixed; float money; except clauses that swallow; missing await; shared state across threads;
str/bytes confusion; dict mutation while iterating; integer division changes.
Security: subprocess with shell=True or os.system; eval, exec, pickle, marshal, yaml.load without
SafeLoader; SQL built with f-strings or %; Jinja autoescape off and Markup() on input; os.path.join
with an absolute or ".." component; tarfile/zipfile extraction; requests(verify=False); SSRF from
user URLs; "==" on secrets instead of hmac.compare_digest; assert used for security checks
(removed under -O); FastAPI/Django/Flask routes lacking the dependency or decorator their
neighbours have; mass assignment through **kwargs; ORM raw() and extra().
</language>
