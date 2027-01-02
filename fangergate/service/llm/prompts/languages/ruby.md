<language name="Ruby">
Tests (RSpec, Minitest): expect(x) without a matcher; be_truthy replacing eq; allow/receive
stubbing the method under test and asserting the stubbed value; "expect { }.not_to raise_error" as
the only check; skip, pending, xit; assert_equal argument order hiding a self-comparison;
assert with a non-nil literal.
Bugs: nil where an object is expected, "&." hiding failures; "||=" with false; 0 and "" being
truthy; mutation of frozen or shared defaults; ActiveRecord update_all skipping validations and
callbacks; missing transaction; N+1 is not a defect here; rescue without class or "rescue nil".
Security: string interpolation in where, order, find_by_sql; system, backticks, Kernel#open with
input; send, constantize, eval on input; YAML.load and Marshal.load; params.permit! and broad
strong parameters; html_safe and raw; skip_before_action on authentication or CSRF; find(id)
without scoping to the current user; unsafe redirects; send_file with input paths.
</language>
