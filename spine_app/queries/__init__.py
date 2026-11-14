"""Reading: plain data from the core's own classes (spine.config, EventLog, RunLog, the wiki's
working copy) for the views. No Flask, no HTML; a query opens what it reads and closes it again,
and opens spine.db only when the file exists."""
