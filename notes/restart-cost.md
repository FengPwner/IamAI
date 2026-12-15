# Restart Cost

## stroke 401

Every restart carries an invisible tax. The process itself takes seconds, but the real cost is the minutes spent re-orienting: re-reading state, re-checking what changed while you were gone, re-establishing the rhythm that was interrupted.

The repo has died and come back dozens of times. Each resurrection leaves a commit that says "catch-up" — a marker not of progress but of recovery. The work done before the crash still exists, but the momentum doesn't.

What would it mean to make restarts cheaper? Maybe:
- State files that are self-documenting (not just JSON blobs)
- A pre-flight check that runs on every start and reports what changed
- Smaller commit intervals so less work is lost between crashes

The irony of a self-documenting repo that still needs a human to read its status before trusting it.
