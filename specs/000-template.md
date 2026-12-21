# NNN: Feature name

Issue: #NN · Status: Draft | Approved · Planner model: (e.g. Claude Fable 5.2)

## Goal

One or two sentences: what the household can do after this ships, and why.

## Non-goals

What this deliberately leaves out, so the implementer doesn't build it.

## Acceptance criteria

Each criterion is one observable behavior, testable through the HTTP API or the
page. The test author turns each into at least one test in
`tests/acceptance/test_NNN_*.py`, and the verifier checks each on the demo data.

1. **Given** …, **when** …, **then** ….
2. **Given** …, **when** …, **then** ….

## API and data changes

New or changed endpoints, request and response fields, and database columns
(with the migration in `backend/database.py`). Write "None" if there are none.

## UI changes

Which tab, what appears, and what each new control does. Write "None" if there are none.

## Planner's choices the owner can change

A spec has no open questions. Decide what the issue leaves open, and list here
each choice the owner might want different, with what the other choice would
change. Adding `spec-approved` accepts them. Write "None" if there are none.

## Risks for the reviewer

Where a plausible implementation would be subtly wrong: money math, dates and
time zones, ages and birth years, tax brackets, migrations on the live database.
