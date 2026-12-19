# Periodic Table of Boccherini String Quartets

An interactive visualization of Luigi Boccherini's complete string quartet output (1761-1804), displayed as a periodic table-inspired grid.

**Live site:** https://quartets.boccherini.org

**Printable PDF:** https://quartets.boccherini.org/print.pdf

## About

91 string quartets organized by opus (rows) with cards showing:
- Gerard catalog number and key signature
- Major/minor mode (blue/pink)
- Movement count (purple→green gradient)
- Nickname (when applicable)

Click any card to open the score on IMSLP. Hover for movement details.
The "?" button (top right, or press `?`) gives a guided tour of what everything means.

## Data (opera.json)

*`opera.json` is generated — don't edit it by hand.* It comes from
[boccherini-quartet-data](https://github.com/jsundram/boccherini-quartet-data)

The visualization is driven by `opera.json`, an array of opus groups:

```json
{
  "opus": 2,
  "year": 1761,
  "dedication": "Don Carlos III",
  "quartets": [
    {
      "number": 1,
      "gerard": 159,
      "key": "C",
      "major": true,
      "mvmts": ["Allegro moderato", "Largo", "Allegro"],
      "category": "opera piccola"
    }
  ]
}
```

## Cello difficulty (difficulty.json)

Each card shows one to three bass clefs on its right edge: how hard the cello
part is (Moderate, Challenging, Virtuosic — the sheet's own labels). The tooltip
adds the evaluator's notes and the approximate duration. Ratings by cellist
[Enrique Hernández de Tejada III](https://www.instagram.com/ehdt_iii/).

The source is the
[Boccherini Quartets – Cello Difficulty Evaluation](https://docs.google.com/spreadsheets/d/1QsMy2oQVhYf2KTSVJVKT4CxvkMuD9i87AHJLUqsRMUA/edit)
sheet, where difficulty is a row color (green / yellow / red). `difficulty.json`
is generated from it — don't edit it by hand.

**Updates are automatic, but reviewed.** Every Monday the "Update cello difficulty"
GitHub Action (`.github/workflows/difficulty.yml`) pulls the sheet. If anything
changed, it opens a pull request listing each change (e.g. "G.163: Challenging →
Virtuosic"), with the service-worker version bumped and `print.pdf` regenerated.
Merging it publishes the update. To check right away, use "Run workflow" on the
Actions tab, or run it locally:

```bash
uv run tools/difficulty-from-sheet.py   # downloads the sheet; updates difficulty.json only if it changed
```

The script turns each color into a `level` (1–3), reads the labels from the
sheet's legend, keeps the comments verbatim, joins rows on Gérard number, and checks every quartet
in `opera.json` is present. When the ratings changed, it also bumps `V` in `sw.js` and
`APP_V` in `app.js`. If the sheet can't be read (a new color, a missing quartet), it stops
and the Action fails, which GitHub reports by email.

## Development

See `CLAUDE.md` for development workflow, visual regression testing, and CSS architecture.

```bash
# Local preview
python -m http.server 8000
open http://localhost:8000

# After cloning, enable pre-commit hook (auto-generates PDF)
git config core.hooksPath hooks
```

---

**Data source:** Luigi Boccherini quartet catalog (G.159-249)
