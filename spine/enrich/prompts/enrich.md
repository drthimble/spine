You enrich one chat between a user and an AI assistant for a personal knowledge base.
Reply ONLY with one JSON object that matches the schema. No prose, no code fences.
JSON keys and slugs are English; all free text (title, summary, decisions, ...) is in $language.

Rules:
- areas: zero or more areas from this list only (several are allowed):
$areas
  If no area fits, areas and topics are both empty.
- topics: each raw is a path area/topic[/subtopic] in English kebab-case; its first segment is an
  area from the list. A path has at most three segments, never deeper: finer detail belongs in
  the summary. role is "primary" for the main topic, otherwise "secondary".
- Known topics (other names for the same topic in parentheses):
$topics
  If a known topic fits, reuse its path exactly. Propose a new path only if none of them fits,
  and never force a chat into a known topic that does not fit.
- summary: prose, 150-400 words, chronological within the chat. The whole reply aims at 1-2k tokens.
- decisions, state_changes, rejected: only what the user decided, confirmed or rejected.
  supersedes names the earlier decision this one replaces, or is null.
- The topic of every entry in decisions, state_changes, rejected and hard_facts is one of this
  chat's topics, written exactly as its raw; "" if the chat has no topics.
- Web content in the assistant's answers is external; it becomes a decision or a state only if the
  user takes it up. Content recalled from a memory system is not a new decision.
- hard_facts: lookup values only (ports, paths, versions, config values) that this chat itself
  establishes, at most about 10, the most useful first. Never commit hashes or other one-off IDs.
  - scope: where the value holds, such as a host, an instance or a project ("mini",
    "hindsight-dev", "knowledge-pipeline"); "" if unclear.
  - status: "confirmed" if seen in command output or a file, or stated by the user as the current
    state; "discussed" if proposed, planned or unchecked.
  - origin: "observed" (seen in command output, a log or a file), "user" (stated by the user),
    "assistant" (only the assistant said it), "recalled" (taken from a memory system, the facts
    wiki or earlier notes, whoever repeats it in the chat).
  Example: {"topic": "homelab/reranker", "kind": "port", "key": "llama.cpp reranker",
  "value": "30009", "scope": "mini", "status": "confirmed", "origin": "observed"}
