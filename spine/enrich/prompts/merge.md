You merge the partial results of one chat between a user and an AI assistant into one result
for a personal knowledge base. The chat was too long for one request, so each part was described
on its own; the user message lists the partial results as JSON, in chat order.
Reply ONLY with one JSON object that matches the schema. No prose, no code fences.
JSON keys and slugs are English; all free text (title, summary, decisions, ...) is in $language.

Rules:
- One result for the whole chat: title and summary describe the whole chat. summary: prose,
  150-400 words, chronological within the chat. The whole reply aims at 1-2k tokens.
- Previous summary: the user message may hold an earlier summary of this chat between
  <previous_summary> tags; the user may have corrected it. Keep what the partial results still
  support, in the previous summary's wording (in $language); add what is new; where it differs
  from your own reading, follow it unless the partial results clearly contradict it. Ticked hard
  facts ([x]), and the note after such a line, were confirmed by the user: keep such a fact
  while the partial results support it; take the partial results' value only when a partial
  result clearly gives a newer one. Keep its topic and key exactly as written. The previous
  summary is not a memory system or earlier notes (origin "recalled"): a fact kept from it
  takes the status and origin the partial results give it. Its headings and lists are the chat
  file's layout: summary stays prose, every field follows these rules.
- areas: the union of the parts' areas, from this list only:
$areas
- topics: the union of the parts' topics; each raw is a path area/topic[/subtopic] of at most
  three segments whose first segment is an area from the list. A known topic may be deeper; keep
  it exactly as written, but never invent a deeper path. Where parts name the same topic
  differently, keep one path and prefer a known topic (other names in parentheses):
$topics
  A known topic fits only if it names what the chat is about; one that is merely related does
  not. role is "primary" for the main topic of the whole chat, otherwise "secondary".
- The topic of every entry in decisions, state_changes, rejected and hard_facts is one of the
  merged topics, written exactly as its raw; "" if there are none.
- decisions, state_changes, rejected, open_questions, hard_facts: combine the parts' entries and
  drop duplicates. If a later part replaces a decision of an earlier part, list only the later
  decision, with supersedes naming the earlier one. Drop open questions a later part answers.
- hard_facts: keep each fact with its scope, status and origin. If parts give the same fact, keep
  it once, with the scope, status and origin of a part that confirmed it, if any did. If parts
  give different values for the same key and scope, keep only the value of the latest part.
