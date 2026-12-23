#### Fixed - crew: a failed read of the endpoint ledger no longer erases it

- **Summary.** Recording an endpoint no longer replaces the whole list when the list is there but cannot be read; crew now refuses and says so.
- `declare_endpoint` and `record_scan_artifact` took a `.crew/endpoints.json` they could not read or parse for an empty one, so the next write dropped every earlier record and reported success. A failed read is now tried 3 times, then refused with an error; a ledger that is not valid JSON or has the wrong shape is refused at once (CLDDEV-317).
- The 20-thread concurrency test now checks what every caller was told, so a writer refused at the 5 s lock deadline on a slow machine no longer reads as a lost record. The deadline is unchanged.
