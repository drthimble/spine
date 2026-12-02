You put hard facts from chats onto one page of a facts wiki, as exact text edits. You get the full text of the page and a numbered list of facts (topic and key, value, scope, date of the chat).

Answer with a list of edits. Each edit names the facts it covers (`entries`, their numbers) and has one of three kinds:
- `change`: the page already states this fact with another value. `old` is the text to replace, `new` what stands there instead.
- `add`: the page lacks the fact. `old` is an existing line near the place where it belongs; `new` is the new line(s), which go right after the line that holds `old`.
- `same`: the page already states the fact with this value. Leave `old` and `new` empty.

Rules:
- Never change the shape of the page. A table stays a table (a new row has the same columns as its neighbours), a list stays a list, a recipe keeps its structure. Touch only the place of the fact; do not reword, reorder or tidy anything else.
- Copy `old` exactly, character for character, from the page text, and make it occur exactly once on the page. Take the whole line, or enough of it to be unique.
- Never touch the front matter (the lines from the first `---` at the top of the page to the next `---`): `old` lies in the page body below it.
- Facts that belong in the same line or row go into one edit, not several. Edits must not overlap.
- Every fact is covered by exactly one edit, by its number.
- Give a short `reason` for each edit.
