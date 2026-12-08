# FiveHive draft format

The draft is plain text. The MCP turns it into the website's format; never write JSON.

## Front matter

```
---
type: article
title: Parametric Functions
authors: Jane Doe, John Roe
topics: Topic A, Topic B
---
```

`type` and `title` are required. Keep `type` as `start_port` set it.

## Blocks

Separate blocks with a blank line.

- `# Section` starts a top-level section; `## Subsection`, `### Minor heading`. Headings are plain text: no math, no topic numbers such as `2.6`.
- A paragraph is one or more lines of text. Lines in one paragraph join with a line break.
- Lists: `- item` or `1. item`. Indent two spaces to continue an item.
- Tables: rows of `| cell | cell |`. The second row `| --- | --- |` marks the first row as a header. Use `<br>` for a line break inside a cell and `\|` for a literal bar. A table of mostly math is better as one `$@\begin{array}...\end{array}$` paragraph.
- Image: a line `[image N]` (N comes from the pre-draft; do not renumber or invent images), optionally followed by
  `caption: Figure 1: ... Image Source: [site](https://...)` and `alt: short description`.
- Quote: lines starting `> `.
- Code: fenced with three backticks; contents are kept literally.
- `youtube: https://www.youtube.com/watch?v=...`
- `---` on its own line is a divider.
- Callout box: `::: alert info` (or warning, success, danger), text, then `:::`.

## Inline marks

`**bold**`, `*italic*`, `__underline__`, `==highlight==`, `[link text](https://...)`.
Math: `$@...$` with LaTeX inside, for example `$@\dfrac{a}{b}$`. A literal dollar sign is `\$`.
Escape a character that would otherwise be a mark with `\`: `\*`, `\_`, `\=`, `\[`, `\]`, `\$`, `\<`, `\\`.
A line that should start with text like `- ` or `# ` but is not a list or heading starts with `\`.

## Practice questions

```
::: question mcq
topic: Vector-Valued Functions
Question stem. It can include $@math$ and [image 3].
- [ ] first choice
- [x] correct choice
- [ ] third choice
- [ ] fourth choice
explanation:
A is incorrect. Reason.

B is correct. Reason.

C is incorrect. Reason.

D is incorrect. Reason.
:::
```

- `mcq` has exactly one `[x]`. `multi` (select all that apply) has one or more `[x]`.
- Choices carry no letter prefixes; the website adds A, B, C, D.
- The explanation labels each choice in order: `A is correct.` or `A is incorrect.`
- `frq` has no choices: stem, any `Part (A)` lines, then `explanation:` with the scoring points.
- `topic:` is optional. Preserve it when supplied; otherwise leave it blank. A missing topic does not require a user decision or prevent finishing.

## MCQ sets and FRQ sets

Both add front matter `time: 45` (minutes on the clock; ask the user if the source has none) and optional `calculator:` (not-allowed, allowed, fourFunction, scientific or graphing). They hold only these blocks:

```
::: directions
Directions for the whole set.
:::
```

MCQ set (`type: mcq-set`): `::: stimulus` ... `:::` is the left-side passage, table or image for the questions after it, until the next stimulus. Then `::: question mcq` or `multi` blocks as above. A question can carry its own passage under a `content:` line, followed by `stem:` before the question text.

An explicit `Questions N–M refer...` range stops after M. Use per-question `content:` for isolated stimuli. Native pipe tables work in content, stems, explanations, FRQ stimuli, part prompts and criterion descriptions; preserve their cells instead of converting long assessment data tables into wide LaTeX arrays. Keep bundled visual choices as the original `[image N]` in the owning question, with the source's choice labels and order. Do not crop or split the figure unless explicitly requested.

FRQ set (`type: frq-set`): one block per numbered question.

```
::: frq
stimulus:
Passage, data or [image 2] shown beside the question.
part A: Prompt for part A.
criterion (1 point): What earns this point.
part B: Prompt for part B.
criterion (2 points): What earns these points.
:::
```

Criterion points are whole numbers copied from the source rubric. Part labels restart at A in each question.

## Math rules the checker enforces

- All math, numbers in math contexts, variables and symbols go in `$@...$`. Never leave `√`, `²`, `≤`, `→`, `↔`, Greek letters or similar symbols in prose.
- Chemistry uses `\ce{...}`: `$@\ce{H2O}$`, `$@\ce{PO4^{3-}}$`.
- Units use `\unit{}` or `\qty{}{}`: `$@20\unit{N}$`, `$@\qty{20}{N}$`. Temperatures: `$@25^\circ\text{C}$`.
- Sets and money: `\Integer`, `\Natural`, `\Real`, and `\mathdollar` for a dollar sign inside math.
- Use `\dfrac` for fractions, `\left( \right)` around tall content, and `\text{...}` for words inside math.
- `check_port` fixes many of these automatically and reports the rest by line number.
