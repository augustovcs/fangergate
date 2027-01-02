<language name="C#">
Tests (xUnit, NUnit, MSTest, Moq, FluentAssertions): async void tests or un-awaited
ThrowsAsync/Should calls that never assert; x.Should() with no assertion; Assert.NotNull on value
types; Moq setups that return the asserted value or mock the class under test; [Fact(Skip=...)].
Bugs: async void, .Result/.Wait deadlocks, missing await; deferred LINQ executed twice or after
disposal of the context; missing using/Dispose; NullReference hidden by "!"; struct copies
mutated; DateTime.Now against UtcNow; culture-dependent parsing; double money; lock on this or
strings; EF Core client evaluation and tracking errors; swallowed exceptions; "throw ex" losing
state.
Security: string-built SQL and FromSqlRaw with interpolation into a plain string; Process.Start
with input; BinaryFormatter, TypeNameHandling not None; Path.Combine with rooted input; missing
[Authorize] or added [AllowAnonymous]; antiforgery disabled; Html.Raw on input; certificate
validation callback returning true; System.Random for secrets; over-posting to entities.
</language>
