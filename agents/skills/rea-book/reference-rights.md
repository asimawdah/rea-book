# REA Book — rights for agents

## Layout restoration

- Preserves the user's supplied expressive text; changes presentation (fonts, margins, HTML/DOCX layout).
- Export is **intentionally blocked** until authorization is recorded.
- Agents must obtain an explicit user statement (ownership or permission to transform) before authorizing.

## Study edition

- Exports include chapter headings/titles and **generated study notes** (summaries, key points, questions, concepts), not a reproduction of the book body.
- `rea-book study` adds `study_note` blocks; use `--offline` when no API key is configured.

## Structure only

- Expressive blocks are stripped at analyze time; workspace does not retain a copy of the source file.
- Cannot switch to full layout mode without re-analyzing the original file in a new workspace.

## Changing mode after analyze

```bash
rea-book rights ./workspace --mode study_edition
rea-book rights ./workspace --mode structure_only   # destructive: removes assets/source
```

Stale exports are cleared when the mode changes.