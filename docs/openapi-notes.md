# Notes on openapi.yaml

The service implements `openapi.yaml` as given. These are the changes I would suggest, and the
reading I took where it was open.

## What I would change

1. **`activate` should return 202 and a job.** It may build a whole version, which can outlast an
   HTTP timeout for big files. Builds already work this way; activation could reuse `GET /jobs/{id}`.
2. **Document 422 on `rows` and `rejected`.** A bad `limit` or a cursor that was not issued by the
   service is a 422, which the paths do not list.
3. **Say how rows are compared during activation.** "Rows loaded by both" needs a row identity;
   I use `(source_file, source_row)`, since raw ids change when a file is reloaded.
4. **Return why a person is needed.** A suggestion can be `needs_review` with every check passing
   (for example, a removed required column). A `review_reasons` list would save the reader from
   working it out from `change_type`.
5. **State the order for "lowest source_file".** I compare bytewise (`COLLATE "C"`), so results do
   not depend on the database's locale.
6. **Say what `rollback` checks.** Going back from decimal to integer marks may reject rows, so the
   activation checks cannot apply; rollback only requires the earlier version to be built.

## Assumptions where the contract was open

- `confidence` and column order are not part of a design: changing only them is the same design.
- Values that fail to convert are recorded at check time as well as at build time (rule 1).
- A rejected value's `value` is the raw text as received.
- Repeated IDs in a build are compared after conversion, so `01` and `1` are one integer ID. The
  `id_unique` check compares trimmed text, as the contract specifies.
- integer columns hold any number of digits (no size limit is given), stored as `numeric`.
- `DD-Mon-YYYY` month names are matched exactly (`Jul`, not `JUL`).
- A join with no non-empty left values has a match rate of 0, so it is unsafe.
- A cursor stays on the version it was issued for; passing a different `version` with it is a 422.
- Rolling back a version that was the first one activated is a 409: there is nothing to return to.
- Approving with no request body means approving with no changes.
