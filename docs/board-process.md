# Board process

The board process (columns, owner, goal and exit rule of each column, general rules, merge and deploy) lives in **one place only: the Symban board playbook**. Read it with the MCP tool `get_playbook` (board 1); each agent reads its own role with `get_agent_role` or `whoami`. Re-read it whenever `playbook.version` changes.

This file used to hold a copy of the playbook and fell out of date (K285). It is now only this pointer; do not copy playbook rules back here.

Repo-specific rules that the playbook relies on stay in [`CLAUDE.md`](../CLAUDE.md): who runs the full suite and which commands ("How to run"), how a PR is proved and reverted ("TDD and proof", "Workflow"), and who merges and deploys ("Workflow").
