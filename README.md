# agent-ready

A Claude Code skill that tests whether code, docs or a web page can be read and used by other AI agents.

- **Static scan** (`check.py`, stdlib Python): llms.txt, `.md` copies, heading hierarchy, long sections,
  JS-only pages, tab panels, unescaped table pipes, top-only deprecation notes, env vars used in code but
  not documented.
- **Agent replay**: a fresh subagent tries a realistic task against a scratch copy; its build log is
  checked against real evidence, findings are split into doc bugs and product gaps, and the prompts are
  rerun as regression tests.
- **Push hook**: blocks Claude's `git push` on HIGH findings (e.g. no README).

Based on Tom Johnson's posts [A 2027 roadmap for docs for agents](https://idratherbewriting.com/blog/2027-roadmap-docs-for-agents)
and [the improvement feedback loop](https://idratherbewriting.com/blog/improvement-feedback-loop-docs).

## Install

```
git clone https://github.com/thomasmillercarr/agent-ready ~/.claude/skills/agent-ready
python ~/.claude/skills/agent-ready/check.py --selftest
```

Optional push hook, in `~/.claude/settings.json` (requires Python on PATH):

```json
"hooks": {
  "PreToolUse": [{
    "matcher": "Bash|PowerShell",
    "hooks": [{ "type": "command", "command": "python \"$HOME/.claude/skills/agent-ready/check.py\" --hook", "timeout": 60 }]
  }]
}
```

To push anyway after reviewing the findings, put `AGENT_READY_SKIP=1` in the push command.

## Usage

```
python check.py <repo-dir | file.md | file.html | https://url>
```

Exit 1 on HIGH findings. See [SKILL.md](SKILL.md) for the full workflow.
