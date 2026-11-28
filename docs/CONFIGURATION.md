# Project-local configuration

Copy `config/copy-rules.example.json` to the media project as `copy-rules.json` and edit it to match your product.

- leading_noise: exact leading lines to omit; no broad lyric guessing.
- replacements: literal corrections only; empty by default.
- product_categories: optional filename keyword labels; ambiguous matches fail.
- default_category: generic label for unmatched filenames.

One workspace represents one product. Do not mix assets from unrelated products in the same project. Rules apply to the transcript working copy; original source media and transcripts are not replaced. Keep real product dictionaries and assets private.
