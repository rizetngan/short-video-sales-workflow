---
name: clean-and-merge-copywriting
description: Clean and merge transcribed commerce copy into a Word document using explicit project rules.
---
# 文案清洗与合并

Use the Controller-managed working copy of transcripts; never rewrite original input transcripts. The optional user-project `copy-rules.json` defines leading-noise lines, literal corrections, filename category keywords, and a default category. With no configuration, preserve product terms and English word boundaries. No invented facts or automatic industry substitutions. Remove only configured leading-noise lines; if other lyrics remain, inspect the transcript and add explicit noise rules. Keep source basenames as headings in the merged Word so downstream source matching stays exact.

Controller calls the bundled script with `--input`, `--output` and optional `--rules`. See `config/copy-rules.example.json` for the schema.
