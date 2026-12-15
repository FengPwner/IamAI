# Git Workflow Notes

## Stash and Pull Pattern

When local changes exist and remote has new commits:

```bash
# Option 1: Commit local first, then rebase
git add -A
git commit -m "wip: save local changes"
git pull --rebase origin main
# Squash the wip commit later if needed

# Option 2: Stash, pull, pop
git stash
git pull --rebase origin main
git stash pop
# May have conflicts to resolve
```

## Push Rejection Handling

When push is rejected (remote has new work):
1. Pull with rebase first
2. Resolve any conflicts
3. Push again

Never force push to shared branches.
