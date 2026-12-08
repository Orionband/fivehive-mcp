# **FiveHive Content and Formatting Guidelines**

## **1. Content Preservation**

**Preserve the original article as accurately as possible.**

- Preserve every paragraph, sentence, example, explanation, list, and question in its original order.
- Do not summarize, paraphrase, shorten, rewrite, or introduce new content.
- Correct only minor spelling, grammatical, formatting, and obvious mathematical errors.
- Explicitly report any content corrections, including the original and corrected wording.
- Preserve original bold, italics, underlines, highlights, hyperlinks, and other meaningful emphasis.
- If original colors cannot be replicated, use appropriate bolding, underlining, or highlighting to preserve their intended emphasis.
- Remove unnecessary spaces and maintain consistent formatting.
- Do not add introductory paragraphs, image placeholders, instructions, or other material not present in the source.
- Do not omit content because it is difficult to format.
- Always include the article author's name.
- Include all applicable topic numbers, separated by commas, even when consecutive.
- Place linked YouTube videos on separate lines.
- Use properly formatted ordered and unordered lists.
- Avoid unnecessary alerts, checkboxes, and inline code.
- AI may assist with formatting and LaTeX but must not generate new article content, questions, or explanations.

## **2. Headers**

- Use Header 1 for all main section headings, regardless of the original heading level.
- Use Header 2 for genuine subheadings and Header 3 for deeper subheadings.
- Never underline headers, even if the original source underlines them.
- Do not include the article's topic number or title as a section header.
- Do not use LaTeX inside headers. Use Unicode mathematical symbols when necessary.

## **3. LaTeX and KaTeX**

All KaTeX expressions must begin with `$@` and end with `$`.

### **General rules**

- Put all numbers, variables, equations, inequalities, mathematical symbols, and expressions in math mode.
- Numbers used for counting must also be in math mode. Numbers identifying questions, such as “Question 6,” are exempt.
- Use `\displaystyle` before limits, integrals, and summations.
- Use `\dfrac` instead of `\frac`, except where smaller fractions are more appropriate, such as exponents and root indices.
- Use `\left` and `\right` around mathematical parentheses, brackets, and other paired delimiters.
- Do not use `\mathrm`.
- Units, English words, and special mathematical function names should not be italicized.
- Use `\text{}` for ordinary words within mathematical expressions.
- Maintain consistent function notation throughout each question and, preferably, throughout the article.
- Use parentheses around complicated function arguments.
- Use thousands separators for numbers of 10,000 or greater, preferably `10{,}000` in math mode to avoid unwanted spacing.
- Correct malformed expressions, missing delimiters, invalid commands, and incorrectly escaped backslashes.
- Do not use TikZ or unsupported LaTeX packages.
- Apply these rules throughout articles, questions, answer choices, explanations, and tables.

### **Common LaTeX notation**

| Purpose                         | Command                                        |
| ------------------------------- | ---------------------------------------------- |
| Space                           | `\ `                                           |
| Line break                      | `\\`                                           |
| Plain text                      | `\text{}`                                      |
| Bold text                       | `\textbf{}`                                    |
| Italic text                     | `\textit{}`                                    |
| Bold mathematical symbols       | `\boldsymbol{}`                                |
| Colored text                    | `\textcolor{color}{}`                          |
| Percentage                      | `5\%`                                          |
| Fraction                        | `\dfrac{1}{2}`                                 |
| Ellipsis                        | `\ldots`                                       |
| Dollar sign                     | `\mathdollar`                                  |
| Multiplication                  | `\times` or `\cdot`                            |
| Division                        | `\div`                                         |
| Plus or minus                   | `\pm`                                          |
| Approximately equal             | `\approx`                                      |
| Not equal                       | `\neq`                                         |
| Greater than or equal           | `\geq`                                         |
| Less than or equal              | `\leq`                                         |
| Proportional to                 | `\propto`                                      |
| Therefore                       | `\therefore`                                   |
| Ratio                           | `\ratio`                                       |
| Degrees                         | `\degree`                                      |
| Perpendicular                   | `\perp`                                        |
| Parallel                        | `\parallel`                                    |
| Intersection                    | `\cap`                                         |
| Union                           | `\cup`                                         |
| Integers                        | `\Integer`                                     |
| Natural numbers                 | `\Natural`                                     |
| Real numbers                    | `\Real`                                        |
| Infinity                        | `\infty`                                       |
| Prime                           | `\prime`                                       |
| Limit                           | `\displaystyle\lim_{x\to a}`                   |
| Integral                        | `\displaystyle\int_{a}^{b}f\left(x\right)\,dx` |
| Summation                       | `\displaystyle\sum_{i=a}^{b}`                  |
| Logarithm                       | `\log_b\left(x\right)`                         |
| Natural logarithm               | `\ln\left(x\right)`                            |
| Trigonometric functions         | `\sin`, `\cos`, `\tan`, `\sec`, `\csc`, `\cot` |
| Inverse trigonometric functions | `\arcsin`, `\arccos`, `\arctan`                |
| Greek letters                   | `\alpha`, `\beta`, `\theta`, `\Delta`, etc.    |

Example:

```
$@\displaystyle\lim_{x\to\infty}f\left(x\right)=\dfrac{3}{5}$
```

### **Units and quantities**

- Use `\unit{}` or `\qty{}{}` for quantities with units.
- Do not use `\text{}` or `\mathrm{}` for standard units.
- Use the specified degree notation for temperatures.

Examples:

```
$@20\unit{N}$
$@\qty{20}{N}$
$@25^\circ\text{C}$
```

## **4. Tables**

- Use KaTeX arrays for all tables containing mathematical expressions.
- Standard table formatting may be used for nonmathematical tables.
- Preserve all original headings, values, columns, rows, and their order.
- Use `\begin{array}` with appropriate column formatting.
- Use `\hline` for horizontal borders and `|` for vertical borders.
- Use `&` to separate columns and `\\` to separate rows.
- Use `\text{}` for ordinary text within mathematical tables.
- Use `\boldsymbol{}` for bold mathematical headings.
- Apply all applicable LaTeX formatting rules within tables.
- Add appropriate vertical spacing to rows containing large fractions when necessary.

Example:

```
$@\begin{array}{|c|c|c|c|}
\hline
x & 0 & 1 & 2\\
\hline
f\left(x\right) & 3 & -2 & \text{Undefined}\\
\hline
\end{array}$
```

For rows requiring additional vertical spacing, use:

```
\rule{0pt}{4.2ex}\rule[-2.1ex]{0pt}{0pt}
```

## **5. Practice Questions**

### **General requirements**

- Place all practice questions in dedicated question sections rather than ordinary article paragraphs.
- Preserve the original question wording, order, stimuli, answer choices, and intended correct answers.
- Do not include unnecessary question-number prefixes such as “Question 1:” or “1.” in question text.
- Include the corresponding topic number whenever provided. Flag missing topic numbers rather than guessing.
- Apply all LaTeX formatting requirements to questions, answer choices, explanations, and model answers.
- Preserve bold introductory instructions using `\textbf{}` where necessary.

### **Multiple-choice and multi-answer questions**

- Use multiple-choice questions for questions with exactly one correct answer.
- Use multi-answer questions for questions with two or more correct answers.
- Preserve the original number and order of answer choices.
- Do not manually include A., B., C., or D. prefixes in answer choice text.
- Include periods at the end of answer choices that are complete sentences.
- Format every mathematical answer choice using KaTeX, including standalone numbers.
- Ensure the designated correct answers correspond to the intended answer choices.

Correctly formatted numerical answer choices:

```
$@5$
$@17$
$@27$
$@30$
```

### **Free-response questions**

- Use free-response questions for questions without selectable answer choices.
- Preserve all original questions, question parts, and their order.
- Preserve supplied model answers and explanations.
- Keep free-response questions distinct from multiple-choice questions.
- Do not generate model answers that were not provided.

## **6. Answer Explanations**

When individual answer choice explanations are provided, use the following format:

A is incorrect. Explanation.

B is correct. Explanation.

C is incorrect. Explanation.

D is incorrect. Explanation.

Requirements:

- Preserve every original explanation and its reasoning.
- Begin each individual explanation with the answer choice letter followed by “is correct.” or “is incorrect.”
- Use letters rather than phrases such as “Option 1 is incorrect.”
- Separate each answer choice's explanation with two newline characters, creating a blank line between explanations.
- Never combine all answer choice explanations into one continuous paragraph.
- Preserve sensible spacing between sentences and mathematical expressions.
- Format all mathematical expressions and numbers using KaTeX.
- Separate mathematical or procedural steps onto multiple lines when necessary for readability.
- Do not invent individual answer choice explanations when none were provided.
- Verify that blank lines and mathematical expressions appear correctly in the final content.

## **7. Images, Graphs, and Citations**

- Preserve all original images, graphs, and diagrams at the highest available quality.
- Extract original images rather than taking screenshots whenever possible.
- Do not replace original figures with unrelated or AI-generated images.
- Preserve image proportions, order, placement, captions, and citations.
- Center images when appropriate.
- Avoid unnecessary borders, backgrounds, or stretching.
- Do not insert explanatory image-placeholder paragraphs into articles.
- If images must be handled separately, identify their exact placement using the surrounding article text.
- For images associated with questions or answer choices, identify the corresponding question and answer choice.
- Cite all externally sourced images.
- Place image citations in captions using descriptive hyperlinks instead of displaying raw URLs.
- All graphs must be digitally generated. Flag hand-drawn graphs for review rather than silently replacing them.

Recommended image citation format:

`Image Source: [Source Title] | [Publisher]`

## **8. Stimuli and Supporting Content**

Use a separate content or stimulus section when:

- Multiple questions share a common stimulus.
- A large figure, table, or passage would make the question difficult to read if placed directly within it.
- Supporting information is sufficiently separate from the question stem.

Otherwise, place figures, tables, graphs, passages, and other supporting information directly with the relevant question.

Preserve the relationships between stimuli and their associated questions. Arrange supporting content so students can easily reference the information needed to answer each question.

## **9. Subject-Specific Formatting**

### **Mathematics, Computer Science, and Science**

- Follow all general LaTeX and mathematical formatting requirements.
- Format numbers, variables, quantities, units, and mathematical expressions consistently.
- Use digitally generated graphs.
- Use KaTeX arrays for tables containing mathematical expressions.
- Preserve mathematical notation and scientific terminology.

### **AP Computer Science A and Principles**

- Place multiline code, methods, classes, and programming examples in code blocks.
- Use triple backticks around code within questions.
- Preserve indentation, capitalization, syntax, and line breaks.
- Avoid unnecessary inline code formatting.

### **AP Biology and Chemistry**

- Use the `mhchem` package for chemical formulas, ions, and chemical reactions.
- Use `\ce{}` rather than manually formatting chemical subscripts and superscripts.
- Use `\to` or `\longrightarrow` for chemical reaction arrows outside `\ce{}`, not `\implies`.
- Use `\rightleftharpoons` for equilibrium arrows outside `\ce{}`.
- Format orbital notation using LaTeX.
- All chemical formulas and ions must be in math mode.

Examples:

```
$@\ce{H2O}$
$@\ce{CH4}$
$@\ce{Na+}$
$@\ce{SO4^2-}$
$@\ce{2H2 + O2 -> 2H2O}$
$@\ce{N2 + 3H2 <=> 2NH3}$
$@2p$
```

### **Social Studies and English**

- Format historical documents, excerpts, literary passages, and other quoted sources as quotations.
- Include source attribution separately from the quoted content.
- Preserve original quotation wording and citations.
- Place supporting images, documents, and passages in the appropriate stimulus section.

## **10. Problem Sets and Assessments**

- Include appropriate test directions, including calculator restrictions and other applicable instructions.
- Match assessment timing to the corresponding AP examination's time-per-question ratio.
- Preserve shared stimuli and their associated question sets.
- Apply the same question, answer choice, explanation, and subject-specific formatting requirements.
- Do not introduce unsupported directions, restrictions, or assessment content.

## **11. Quality Control and Validation**

Before finalizing any material, verify the following:

**Content and organization**

- All original content is present and in the correct order.
- No content has been unnecessarily rewritten, removed, or added.
- All original questions, explanations, and model answers are preserved.
- Original bold, italic, underline, highlight, and other meaningful emphasis is preserved.
- Headers are correctly leveled and never underlined.
- Author names and applicable topic numbers are included.
- Spelling, punctuation, and spacing are correct.

**Mathematical and scientific formatting**

- All applicable numbers, variables, symbols, and mathematical expressions use valid `$@...$` syntax.
- `\dfrac`, `\displaystyle`, `\left`, and `\right` are applied correctly.
- Units use the required notation.
- Mathematical tables use KaTeX arrays.
- Mathematical answer choices, including standalone numbers, use KaTeX.
- Mathematical expressions within explanations use KaTeX.
- Chemical formulas, ions, and reactions use appropriate `mhchem` notation.
- No unsupported commands or malformed expressions remain.

**Questions and explanations**

- Questions use the appropriate question type.
- Correct answers and topic assignments are accurate.
- Question text does not contain unnecessary numbering prefixes.
- Answer choices do not contain redundant letter prefixes.
- Complete-sentence answer choices end with appropriate punctuation.
- Individual answer explanations use the correct/incorrect format.
- Blank lines separate individual answer explanations.
- Shared stimuli are correctly associated with their questions.

**Images and other content**

- Images retain the highest available quality.
- Images, captions, and citations are correctly placed.
- Externally sourced images are appropriately cited.
- Code blocks preserve original code formatting.
- Quotations preserve their original wording and attribution.
- All spelling, mathematical, and content corrections are disclosed.

Inspect the actual formatted content rather than simply claiming that these requirements have been satisfied. Investigate any formatting issues and correct them before finalizing.

**The final material must remain faithful to the original source except for necessary formatting improvements and explicitly disclosed minor corrections.**
