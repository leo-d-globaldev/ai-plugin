# Designing a code interface

Read this when the Design section adds or changes an interface in code (a class, a package, an internal service). "Module" here means any such unit of code, **not** a KB module of `kb/modules.yml`. API contracts between systems are written in the spec itself.

## Words

- **Interface:** everything a caller must know: signature, and also invariants, ordering, errors, config, performance.
- **Deep:** much behaviour behind a small interface. **Shallow:** an interface about as complex as what is inside. Aim for deep.
- **Seam:** a place where behaviour can be changed without editing the code there; tests go through it.

## Checks

- Fewer methods? Simpler parameters? More complexity hidden inside?
- **Delete test:** imagine the unit gone. Complexity disappears → it only passed things through. It reappears in every caller → it earns its place.
- **The interface is the test surface.** Having to test past it means the shape is wrong.
- **One implementation is not a seam yet:** add the abstraction when something really varies.
- Accept dependencies instead of creating them; return results instead of changing inputs.

## When the shape is contested

Sketch two different shapes (types and signatures, how a caller uses each), compare them on what a caller must know, and put the rejected one with the reason under the options of the Design.

---
Adapted from `codebase-design` in mattpocock/skills (MIT); see `THIRD_PARTY.md` at the plugin root.
