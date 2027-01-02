<language name="TypeScript and JavaScript">
Tests (Jest, Vitest, Mocha, Playwright): expect(x) with no matcher; promises not awaited or
returned, so asserts run after the test ends; expect inside a catch or callback that may never run
without expect.assertions; toBeDefined/toBeTruthy replacing exact matchers; toEqual ignoring
undefined properties; jest.mock of the module under test; updated snapshots that now record wrong
output; fake timers never advanced.
Bugs: "==" coercion; "||" where "??" is needed (0, "", false); missing await, async callbacks in
forEach, unhandled rejections; Array.sort without comparator on numbers and in-place mutation;
parseInt and Number of empty string; optional chaining that turns an error into undefined; "as" or
"!" hiding null; stale closures and missing dependencies in React hooks; Date month offsets; float
money; shared mutable module state between requests.
Security: innerHTML, dangerouslySetInnerHTML, document.write, javascript: URLs; eval, new
Function, setTimeout with strings; SQL or Mongo filters built from input (operator injection);
child_process.exec; path.join/resolve with user segments; prototype pollution through deep merge
of input; SSRF in fetch; CORS reflecting origin with credentials; JWT decoded instead of verified,
"none" algorithm; middleware missing on a route or registered after it; secrets exposed to client
bundles; open redirect; postMessage without origin check.
</language>
