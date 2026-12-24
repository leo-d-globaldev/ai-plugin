---
kind: http            # http | event | schema | lib | file
provider: <module>
consumers: [<module>, <module>]
defined-in: [<repo:path>]   # the files whose change changes this contract; $gdv-ai-kit:ship-review lists the consumers when one changes
---

# <contract name>

<!-- kb/contracts/NAME.md. Short: the shape and the rules, not the code. Point to the defining file. -->

## Summary

<Operations or payloads in a few lines.>

## Error cases

- <...>

## Compatibility rule

<What may change without telling the consumers, and what may not.>
