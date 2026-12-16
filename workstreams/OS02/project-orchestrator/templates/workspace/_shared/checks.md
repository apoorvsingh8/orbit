# Orbit stage check policy

A stage's output and check live in its `output/` directory. Create that directory when the stage first writes there. The checker writes `pass` or `fail: <specific reason>` on the first line of `check.md`, followed by who checked, what they observed, and the UTC time in ISO 8601 format with a Z suffix. Keep check evidence local and use workspace-relative references where practicable.

Start a downstream stage only after its predecessors pass. After changing an input or output that a check relied on, repeat that check and any dependent checks before advancing. For a new run, use a fresh workspace so its artifacts and checks have their own paths.
