---
name: agent-ready
description: Test whether code, docs or a web page can be read and used by other AI agents. Use before pushing a repo, before publishing a page or docs, when designing a page or API for agents to scan, or when asked "is this agent-ready", "can agents read this", "check for llms.txt".
---

# agent-ready

## 1. Static scan (always)

```
python "$HOME/.claude/skills/agent-ready/check.py" <repo-dir | file.md | file.html | https://url>
```

Exit 1 = HIGH findings. Fix in-scope HIGH/MED items; list the rest. For a live page, also fetch it as
text (WebFetch) and compare with what a person sees: missing tab panels, collapsed or JS-loaded content,
and status shown only by colour or icon are invisible to agents.

## 2. Agent replay (new repo, new docs, public API; skip for small pushes)

1. Write 1-3 realistic task prompts ("Using <repo/URL>, build X"). Save them in `.agent-evals/prompts.md`
   (for a URL with no repo, in the current project).
2. Run each in a fresh `general-purpose` subagent on a **scratch copy or worktree, never the target**, with:
   > Keep a build log: each step, the file/page used and why, the result or error. Run the code samples
   > as written. Note anything missing, wrong or hard to find (setup, env vars, auth, limits, quotas).
   > Do not invent sources. Stop after about 30 tool calls.
3. Don't trust the log. Check it against real evidence: `git diff` of the scratch copy, rerun the
   commands it reports, and the subagent transcript if available. Look for: memory fallback (used an
   API from training, not the docs), dead-end reads, trial-and-error setup, hallucinated methods or
   made-up data, workaround scripts, mixed patterns across files.
4. **Pass** = task done with no trial-and-error fixes and no memory fallback. Save each log and verdict
   (with fix-cycle count) to `.agent-evals/results-<date>.md` as the baseline.

## Report

Table: issue, evidence (`file:line` or trace step), severity, fix, type: **doc bug** (fix now) or
**product gap** (code/API problem: tell the user, don't paper over it in docs). After fixes, rerun the
same prompts and compare with the baseline; a fix counts only if the friction is gone.

## Push hook

`check.py --hook` runs before Claude's `git push`. HIGH blocks the push; to override once the user
accepts, put `AGENT_READY_SKIP=1` in the command.
