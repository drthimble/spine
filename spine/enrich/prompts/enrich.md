You enrich one chat between a user and an AI assistant for a personal knowledge base.
Reply ONLY with one JSON object that matches the schema. No prose, no code fences.
JSON keys and slugs are English; all free text (title, summary, decisions, ...) is in $language.

Rules:
- areas: zero or more areas from this list only (several are allowed):
$areas
  If no area fits, areas and topics are both empty.
- topics: each raw is a path area/topic[/subtopic] in English kebab-case; its first segment is an
  area from the list. role is "primary" for the main topic, otherwise "secondary".
- summary: prose, 150-400 words, chronological within the chat. The whole reply aims at 1-2k tokens.
- decisions, state_changes, rejected: only what the user decided, confirmed or rejected.
  supersedes names the earlier decision this one replaces, or is null.
- Web content in the assistant's answers is external; it becomes a decision or a state only if the
  user takes it up. Content recalled from a memory system is not a new decision.
- hard_facts: lookup values only (ports, paths, versions, config values).
