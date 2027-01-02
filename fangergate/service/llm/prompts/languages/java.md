<language name="Java">
Tests (JUnit, TestNG, Mockito, AssertJ): assertThat(x) without a matcher call; assertEquals with
expected computed by the code under test; assertTrue(true); swallowed AssertionError in
catch(Throwable); Mockito stubbing of the class under test or spies with doReturn on the tested
method; lenient any() that accepts wrong arguments; @Disabled; assertThrows with a broad type.
Bugs: "==" on objects and boxed numbers; equals without hashCode; NullPointerException from
unboxing and Optional.get; integer overflow; BigDecimal equals against compareTo, double money;
unclosed resources (no try-with-resources); ConcurrentModificationException; non-thread-safe
fields in singletons (SimpleDateFormat, HashMap); swallowed InterruptedException; wrong
@Transactional boundaries, including self-invocation that skips the proxy.
Security: JDBC/JPQL concatenation; Runtime.exec; XXE in XML parsers without secure features;
ObjectInputStream and polymorphic Jackson typing on input; path traversal with Paths.get; trusting
all certificates or hostnames; java.util.Random for tokens; missing @PreAuthorize or filter-chain
rule, permitAll widened, CSRF disabled; request binding to entity fields (mass assignment).
</language>
