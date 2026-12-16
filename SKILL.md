---
name: code-review
description: Review the current diff, or a PR number, branch or path given as the argument, for correctness bugs. One pass on Sonnet, no subagents, at most 8 findings. For the full built-in review (levels, ultra, --comment, --fix) use /review.
argument-hint: "[PR number | branch | path]"
context: fork
model: sonnet
effort: medium
---

Review target: $ARGUMENTS (empty means the current branch).

## 1. Gather the diff

With a PR number or URL: `gh pr diff <n>`. Otherwise `git diff @{upstream}...HEAD`, falling back to
`git diff main...HEAD`, and add `git diff HEAD` when there are uncommitted changes. That diff is the scope.

## 2. Find candidates: 4 angles, in this context, no subagents

Up to 4 candidates per angle, each with file, line, a one-line summary and a concrete failure scenario.

- **A. Line by line:** read each hunk and its enclosing function. Wrong conditions, off-by-one, null deref,
  missing await, swallowed errors.
- **B. Removed behavior:** for each deleted or replaced line, name the invariant it enforced and find where it is
  re-established.
- **C. Callers:** grep the callers of each changed function. New preconditions, changed return shapes, new
  exceptions, ordering.
- **D. Conventions:** read the CLAUDE.md files that govern the changed files. Flag a violation only when you can
  quote the rule and the line.

## 3. Dedup and rank

Merge duplicates (same defect, same place). Do not re-verify. Sort by severity.

## Output

A JSON array of at most 8 objects, most severe first:

```json
[{"file": "...", "line": 123, "summary": "...", "failure_scenario": "..."}]
```

If nothing survives, return `[]`. Do not invent findings to reach a number.
