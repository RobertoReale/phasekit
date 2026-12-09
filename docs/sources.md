# Sources: why phasekit is built this way


Most of phasekit came from running it and fixing what broke. These are the published
sources that reached the same conclusions, or that shaped a later change, so that "why is
it done like this?" has an answer you can check.

- **A fresh session per unit of work, oriented by notes and git, verified at the start.**
  Anthropic, [Effective harnesses for long-running agents](https://www.anthropic.com/engineering/effective-harnesses-for-long-running-agents)
  (2025): each session reads a progress file and the git log, checks the app still works,
  does one feature, tests it and ends with a commit. Here: one target per conversation,
  the handoff, CHECK FIRST, one commit per task.
- **Compaction, structured notes kept outside the context window.** Anthropic,
  [Effective context engineering for AI agents](https://www.anthropic.com/engineering/effective-context-engineering-for-ai-agents)
  (2025). Here: `autoCompact`, the handoff, the lessons store.
- **Instructions are context, not enforcement.** Claude Code documentation,
  [How Claude remembers your project](https://code.claude.com/docs/en/memory): to guarantee
  something happens, do not rely on a line in a prompt. Here: the gates are run by
  phasekit itself before every merge, whatever the agent reported.
- **Edit a growing list item by item, never rewrite it whole.** Zhang et al.,
  [Agentic Context Engineering](https://arxiv.org/abs/2510.04618) (2025), on "context
  collapse". Here: the LESSONS operations.
- **Let later experience raise and lower what was learned.** Zhao et al.,
  [ExpeL: LLM Agents Are Experiential Learners](https://arxiv.org/abs/2308.10144) (AAAI
  2024), with its ADD / EDIT / UPVOTE / DOWNVOTE insight list. Here: lesson scores.
- **Agents write confident, wrong conclusions and then act on them.**
  [Honest Lying: memory confabulation in reflexive agents](https://arxiv.org/abs/2605.29463)
  (2026), and the survey [Memory for Autonomous LLM Agents](https://arxiv.org/abs/2603.07670)
  (2026), which proposes requiring evidence for every reflection. Here: evidence is
  mandatory, a target cannot confirm its own lesson, one contradiction retires a new one,
  and a lesson never overrides a gate.
- **Fresh context every iteration beats one long conversation.** Geoffrey Huntley's
  [Ralph loop](https://ghuntley.com/ralph/), the simplest form of the idea:
  `while :; do cat PROMPT.md | claude; done`. phasekit is the same loop with a plan,
  branches, gates, limit handling and a verdict on every iteration.
- **Route by difficulty, escalate on failure.** Moslem & Kelleher,
  [Dynamic model routing and cascading for efficient LLM inference](https://arxiv.org/abs/2603.04445)
  (2026): cascade routing beats routing or cascading alone, and quality estimation is the
  key factor. Here: tiers (routing) plus fixRounds (escalation), and a classifier that says
  why it chose. Agent-level results: [AgentRouter](https://arxiv.org/abs/2609.22951) (2026).
- **A reviewer of another family.** Judges favour outputs like their own
  ([Wataoka et al.](https://arxiv.org/abs/2410.21819), [arXiv 2604.22891](https://arxiv.org/abs/2604.22891));
  a verifier from a different family catches inconsistencies the same model misses
  ([arXiv 2604.21282](https://arxiv.org/abs/2604.21282)); but different providers still fail
  together more than chance ([arXiv 2609.03422](https://arxiv.org/abs/2609.03422)), and most
  shared failures trace back to the specification ([N-version programming with coding agents](https://arxiv.org/abs/2606.20158)).
  Here: reviewModel takes several, of any family, and the plan stays the first defence.
- **What each CLI loads, and how to prompt each family.** Antigravity's
  [rules](https://antigravity.google/docs/rules/) and [CLI best practices](https://antigravity.google/docs/cli/best-practices/)
  (AGENTS.md / GEMINI.md, verification, plan then execute); Google's
  [Gemini 3 developer guide](https://ai.google.dev/gemini-api/docs/gemini-3) and
  [what's new in Gemini 3.5](https://ai.google.dev/gemini-api/docs/whats-new-gemini-3.5)
  (concise prompts, thinking levels, more tool calls at higher levels); Anthropic's
  [prompting best practices](https://platform.claude.com/docs/en/build-with-claude/prompt-engineering/claude-prompting-best-practices)
  (state in git and structured files, verification tools, say when context is compacted).
  Measured behaviour of Gemini and Claude agents: [DataCamp](https://www.datacamp.com/blog/gemini-cli-vs-claude-code)
  and [index.dev](https://www.index.dev/blog/gemini-pro-vs-claude-for-coding) comparisons;
  benchmarks of [Gemini 4 Argon vs Claude Opus 5.5](https://www.datacamp.com/blog/gemini-4-argon-vs-claude-opus-5-5)
  and [Gemini 4 Carbon vs Claude Opus 5.5](https://www.lindy.ai/blog/gemini-4-carbon-vs-claude-opus-5-5),
  whose small gaps come from different harnesses and deserve caution.
