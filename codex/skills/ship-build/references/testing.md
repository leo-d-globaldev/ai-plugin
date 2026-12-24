# Writing tests that are worth keeping

Read this before you write or change a test.

## Where the test goes

Test at a **public interface**: the place where a caller or user sees the behaviour. The plan's Proof table names it for each criterion. A test should read like a line of the spec ("user can check out with a valid cart") and survive a refactor that keeps behaviour.

## Judge each test by two edits

- Break the behaviour (wrong value, effect skipped or done twice): the test must fail.
- Change the internals and keep the behaviour: the test must still pass.

## Traps

- **Tied to the implementation:** mocks your own modules, tests private functions, asserts call order, or checks the database behind the interface's back.
- **Passes by construction:** the expected value is computed the way the code computes it. Take it from the spec, a worked example or a literal checked by hand.
- **A mock that lies:** returns or raises what the real service never would. Take its behaviour from the docs, the types or a recorded response.
- **All tests first, then all code:** write one test, make it pass, then the next, so each one uses what the last one taught.

## Mocks

Only at the edge of the system: external APIs, time, randomness, and sometimes the database or file system (prefer a test database). Never your own code. Pass the outside client in, rather than creating it inside the function; one function per outside operation is easier to fake than a generic `fetch`.

## Red before green

See the test fail for the expected reason before the code exists or before the fix; a test never seen failing proves nothing. Then run the whole suite, not only your file, and name any failure you did not cause.

---
Adapted from `tdd` in mattpocock/skills (MIT) and ideas from pstack; see `THIRD_PARTY.md` at the plugin root.
