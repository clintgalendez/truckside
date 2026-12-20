# 1. Record architecture decisions

- Status: Accepted
- Date: 2026-12-20

## Context

The project is built by one engineer, issue by issue. Many choices (scope cuts, failure handling,
which AI output to trust) are reasonable either way, and the reasons are easy to forget. Reviewers
also need to see why the code looks the way it does, not only what it does.

## Decision

Record each significant or non-obvious decision as a short Markdown file in `docs/decisions/`,
numbered in order, with the sections Context, Decision and Consequences. Records are not edited
after acceptance except to change their status; a later record supersedes an earlier one.

A decision is significant if it is hard to reverse, affects more than one module, trades off a
quality attribute (reliability, security, cost), or resolves an ambiguity in the requirements.

## Consequences

- Pull requests that make such a decision include the record, so it is reviewed with the code.
- The records double as onboarding material and as an honest list of the trade-offs taken.
