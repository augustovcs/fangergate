# ADR 0001: what the repository graph records

Date: 2027-01-02. Status: accepted, not implemented (#86).

## Context

The LLM stage needs to know what a change affects. The graph holds files, functions, classes, imports, calls and test links, built from the base commit of the pull request.

Two gaps showed up:

- In psf/requests#6667 the defect is a module-level variable shared by every connection. The graph cannot say who uses a variable.
- Code the pull request adds is not in the graph, and neither are inheritance or which class a method belongs to.

## Decision

- Add module-level and class-level variables, with the code that reads them.
- Add inheritance and interface implementation edges, and link methods to their class.
- Lay the changed files of the pull request over the base graph. The cached base graph stays built from base only, so the pull request cannot poison it.
- Do not add local variables: they do not leave their function, which already goes to the model whole.
- Do not add comments: retrieval by embedding already reads text.

## Alternatives considered

- Every variable as a node: a much larger graph for questions nobody asks.
- Depending on graphify: it was the inspiration, but FangerGate keeps its own small implementation.

## Consequences

A bigger cache and a slower first build on large repositories, to be measured against the benchmark. Edges stay matched by name and path, not by type.
