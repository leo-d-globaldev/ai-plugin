# <module name>

<!-- Card of one module (kb/modules/NAME.md), at most 150 lines. Write only what the code does not say cheaply; point to repo:path:symbol instead of copying code, dependency lists or entity fields. Never a data value (class B). -->

## Purpose and boundaries

<What the module is for, and what it is not. Two or three sentences.>

## Responsibilities

- <...>

## Contracts

- Provides: <contract name> (kb/contracts/NAME.md)
- Uses: <contract name> from <module>

## Entities owned

- <Entity>: `repo:path:symbol`

## Flows across modules

- <trigger> -> <this module> -> <other module> (sync | async): <what happens>

## Invariants and gotchas

- <what a change here must keep true; what surprised people>

## Decisions

- <kb/decisions/NNNN-slug.md>: <one line>

## Where to look

- `repo:path:symbol`: <what is there>

## Verified

- <repo>: <commit> (<date>)
