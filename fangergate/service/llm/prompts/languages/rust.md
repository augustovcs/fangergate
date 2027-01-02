<language name="Rust">
Tests: #[ignore]; #[should_panic] without expected text accepting any panic; tests returning
early on Err; assert_eq of a value with itself; mock traits that return the asserted value;
cfg(test) branches in production code that replace the logic under test.
Bugs: unwrap, expect or indexing on input that can be absent or out of range; "as" casts that
truncate or change sign; overflow that wraps in release; let _ = on a Result that matters; holding
a std Mutex guard across await; cancellation-unsafe futures in select!; deadlocks from lock order;
Drop-order assumptions; slicing strings inside a UTF-8 character.
Security: unsafe blocks with unchecked lengths, aliasing or lifetimes; from_raw_parts and
set_len; format! into SQL; Command with "sh -c"; PathBuf::join with absolute or ".." input;
disabled TLS verification (danger_accept_invalid_certs); non-constant-time secret comparison;
non-cryptographic rng for tokens; unbounded allocation from a length field; missing auth
extractor or layer on a route.
</language>
