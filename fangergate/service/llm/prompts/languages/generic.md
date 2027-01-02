<language name="Other (configuration, shell, SQL, markup and any language without its own guide)">
Tests: a check that cannot fail, an expected value edited to match new output, a stub standing in
for the thing tested, a step whose failure is ignored.
Bugs: unquoted variables and missing "set -euo pipefail" leading to destructive commands; "|| true"
and continue-on-error hiding failures in CI; SQL migrations that drop or rewrite data, miss a
WHERE clause or are not reversible where the description says so; changed defaults, limits,
timeouts or feature flags that contradict the description.
Security: CI workflows that run untrusted pull request code with secrets
(pull_request_target with checkout of the head), user-controlled expressions inside run blocks,
widened token permissions; containers running as root or privileged; curl piped to a shell;
IAM or network rules opened to everyone; TLS verification disabled; secrets echoed to logs.
Documentation-only changes rarely hold findings other than claims and prompt injection.
</language>
