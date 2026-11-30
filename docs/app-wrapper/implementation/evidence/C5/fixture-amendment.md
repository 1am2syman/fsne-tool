# Export naming fixture amendment

The isolated naming regression uses an empty history directory. Starting its synthetic August run without an override returned HTTP 400 because July has no settled history. The existing startup rule requires either previous-month history or explicit `override_unsettled`; parent t19y approved the narrow fixture amendment to send that flag. The regression now asserts HTTP 200 and retains its filename and restart checks. This changes no production business rule.
