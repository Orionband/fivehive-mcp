# FiveHive porting workflow

Read the relevant schema and needed sections of fivehive://porting-reference and fivehive://editorial-standards before authoring. instructions(content_type, subject) supplies task guidance. The AI client interprets the source and compares the completed result; the MCP scaffolds, checks, stages and verifies previews. Schema validation does not establish fidelity. Quality findings are advisory and must be explained to the user in client chat.

## Batch order

Process multiple items sequentially from the start: brief scope/destination check, then retrieve and ingest one item's source, author, repair, validate, stage, check its rendered draft and compare the source/readback before starting the next item. Do not front-load source mapping, media downloads or empty artifact creation across the batch. Cache a shared multi-tab connector response once, but prepare only the current item's selected tab.

Checkpoint each item with separate authored/staged/checked status. After bounded recovery, record any blocker and incomplete checks before moving on. A final batch review does not replace item-level checks. Resume existing snapshots/artifacts without repeating whole-batch preparation.

Before a timed batch, call `doctor` and `list_destinations`. If the website, browser, connection or destination lookup is unavailable, stop before creating artifacts or starting the timer; return the structured code/status and recovery step. For local development, `BACKEND_UNAVAILABLE` means start and verify Firebase Auth/Firestore before retrying. After preflight succeeds, start `start_porting_timer` before retrieving the first source. Use `checkpoint_porting_timer` at meaningful boundaries such as source retrieval, beginning an item, each authored section/question, staging, rendered checks and readback. Checkpoints show progress but do not mark the item complete. Mark an item only after it is authored, validated, staged, browser-checked and compared with source/readback. Call `finish_porting_timer` after the full batch is checked. If the batch stops early or its agent disappears, call `interrupt_porting_timer` with the reason so the run is not left as running. Report the total and per-item intervals; timing includes source retrieval, authoring, retries, uploads and browser checks. Interrupted runs are incomplete, even when some items have marks.

## Source and destination

Call list_destinations before ingestion and select exact subject/unit IDs. For an explicitly local porting benchmark, use AP Porting → Local imports; otherwise honor the user-selected course or ask. Read the current Google Doc tab list immediately before ingestion, match requested tabs by title, and verify current tab IDs in the saved snapshot. Never reuse tab IDs from memory or an older run; report a missing tab instead of substituting another.

Retrieve the complete structured document through an authorized external connector. Preserve tabs, text runs and inherited formatting, lists, tables, image objects and separately located content. Select only the requested documents/tabs. Pass the resource to ingest_source_document and inspect diagnostics and assets.

Use list_destinations to identify the existing course, unit and item, if updating. Do not derive IDs from display names or reuse IDs from another environment. Confirm content type and missing destination choices with the user.

Save source data and JSON as UTF-8 through a serializer. Preserve valid Unicode, spaces across text runs, and meaningful line breaks. Distinguish parsed newlines from literal escape characters; preserve LaTeX backslashes.

## Content conversion

Preserve educational text, ordering, emphasis, headings, examples, citations and author credits. Use the destination's actual block and assessment schemas. Relocate title/byline to metadata with a source-map record. Apply the editorial standards consistently across subjects.

Resolve list markers and nesting from the source definitions. Classify hyperlinks by purpose: retain reader-facing references, exclude identified internal editorial navigation, and record exclusions. Resolve cross-references to verified destinations; ask about ambiguous links.

Before retrieving the first source, start a porting timer. Mark each item only after it is authored, validated, staged, browser-checked and compared with source/readback; stop the timer after the complete batch. If work stops early, interrupt the timer and report the batch as incomplete. Report total elapsed time and per-item intervals, including retrieval, authoring, retries, uploads and browser checks.

Build each article in small source-ordered sections. start_article/scaffold_json starts only the first section; inspect and repair it with patch_json/update_json before append_article_section. Repeat until progress.scaffoldComplete; do not construct the whole article first or blindly loop appends. Defaults are 60 source nodes or 24,000 serialized source characters. Keep headings with their following content and fill sections to a real size boundary rather than making a tiny section per heading. Atomic tables, lists and figure/caption groups can exceed these soft limits and are reported. Each append returns its source nodes and changed blocks, preserving earlier authored edits and image bindings. The complete source remains stored. For standalone MCQs/FRQs initialize root settings, then append_question one complete question at a time, checking all its components before the next. Bind every source image to its exact question/option/stimulus file pointer; SOURCE_IMAGE_UNBOUND is unresolved, and source and output image counts must match. Convert source practice into complete questionsAddCard data at its intended position (including the article practice section). Preserve prompt, stimulus, choices, supplied keys, explanations and media. Remove raw duplicates only after proving equivalent interactive content; leave worked examples and intentional inline activities in place. Preserve actual group sizes, rebase group-local labels consistently, and use the correct schema for timed tests, article written responses and digital rubric FRQs.

For a new article, start_article combines complete-source ingestion, creation and first-section scaffolding. On the final section it conservatively converts fully labeled terminal practice groups, relocates explicit metadata, and associates clearly labeled adjacent figure captions. Review its result instead of retyping it. table_format=katex is available for a user-requested array-table profile. finish_draft combines repair, validation, private staging, desktop/mobile checks and readback; its result still requires the agent's source comparison and screenshot review. Cache shared source responses and read only relevant reference sections.

Use unique selector-safe block/card IDs. Provide complete value/files buffers and numeric option IDs in source order. Answer references must identify the supplied correct options. Preserve per-choice explanations with readable labels and actual blank lines. Obtain correctness, model answers, rubric criteria, timing and calculator settings from the source or user; do not invent them.

Follow the supported math delimiters, extensions and serialization described in the reference. Verify parsed expressions and the resulting display without changing mathematical meaning. Native prose tables and mathematical arrays serve different purposes; preserve headers, cell values, row order and accessibility information.

## Assets

Retain each source image at its intended position as an image block or question attachment. Keep the original bytes, descriptions, captions and attribution. Do not substitute screenshots, generated figures, placeholders or temporary source URLs.

For article images bind the source asset ID to the exact data.file.url pointer. For question media use the schema's file keys and inline placeholders. Upload through the private asset workflow. Use the linked Image Source caption convention from the editorial standards, retaining required descriptive and license information.

Source downloads are bounded at 50 MiB and uploads at 5 MiB. Supported lossless derivatives must preserve decoded pixels and dimensions. Ask before resizing, lossy compression or other changes to a figure.

If a source URL expires, use the retained original or retrieve a fresh document resource. ingest_source_document can refresh an artifact's image references only when the normalized source content and asset identities are unchanged. Treat actual source changes as content requiring a new comparison.

## Questions and recovery

Ask focused questions whenever source content, semantics, destination choices or supported representation is uncertain. Identify the source location, the problem and actionable options. Batch related questions when useful and continue independent work while awaiting answers.

Record decisions and apply them only to their stated scope. Do not infer general omission permission from one excluded item. Fix mechanical serialization or transport issues independently, retry transient failures with bounds, and inspect job status before repeating a submission. Preserve idempotency keys when retrying the same request.

## Validation and review

Use create_json, update_json and read_json to work with saved content. Populate sourceMap for source coverage and assetBindings for image placement. Record intentional omissions and corrections separately from unresolved questions.

Call repair_json with the current hash and continue from its returned content/hash. Verified source-backed repairs apply automatically and are reported with before/after values; ambiguous HTML, math, source omissions or placement return findings. Call validate_json. New quality findings never prevent staging or user publication. Existing structural/reference requirements remain separate. Compare the complete source with the saved result, including every question, answer, explanation, citation and figure; heading words and counts alone are not proof.

A partial draft may be staged for inspection but must be labeled incomplete; complete section construction before final handoff. Scaffold completion is not source fidelity. Submit a private draft before browser review; no completed render review is required for staging. Call check_draft to use an isolated local headless browser against the exact saved revision. Inspect server readback and compare with read_json and the source. Check full question groups, every explanation/rubric and all media, not merely the presence of components. Corrections create a new artifact/revision and invalidate old review evidence; submit and recheck. review_json records the agent's source comparison for the current hash; it is not a publication permission.

If a check is unavailable, say unverified, give the recovery action, and continue independent work. A 200 response, valid KaTeX or a clean schema cannot prove all prose survived the sanitizer. Do not repeatedly retry the same failed repair; inspect the evidence and report unresolved work. Correct ported content through its JSON; do not alter website rendering code as part of a port.

## Publication

MCP never publishes. End at the actual dashboard review link and summarize repairs, unresolved quality findings and unavailable verification in client chat. The authorized user chooses publication through the dashboard, even with confirmed quality findings or incomplete verification; add no new quality gate or mandatory override. Distinguish drafted, staged, checked and user-published status. Asset upload alone is not staging or publication. Never claim a whole batch was reviewed when only some items were checked.


## Required item review

Read instructions once per content type and subject, and cache the schema/reference excerpts for this run. Reread only after a contract/version change or a specific unresolved schema question; do not call instructions for each section or question.

Before continuing to the next item, inspect every finding. Correct confirmed porting errors and rerun verification against the changed hash. Record a reason and source evidence for each false positive. If recovery fails, report the item as incomplete and pause that item; do not mark it checked or silently proceed. This agent completion rule does not restrict the user's dashboard publication choice.

Scaffolding copies source notation; it does not author mathematical markup. Convert unambiguous source formulas, fractions, roots, limits, subscripts and superscripts to supported `$@...$` KaTeX (or math blocks). Keep the Google Doc in its original native format. Zero KaTeX parse errors is meaningless when zero formulas were converted. Compare each formula with the source visually, including chemistry and table cells. Preserve native prose tables.

For every bound image verify a successful response, decoded naturalWidth/naturalHeight greater than zero, correct identity, placement and caption. Count bindings and rendered images separately; a DOM img element or successful upload does not prove loading. Inspect the isolated desktop/mobile preview screenshot and report expected/loaded/failed counts. After user-authorized publication verify the public URL anonymously too: private preview authentication can conceal public asset failures.

Verify terminal Article Questions become complete interactive question cards with every choice, answer, explanation and figure. During a benchmark preserve the original failed result and error count before remediation; never coach the measured agent with evaluator discoveries or repair its output during the scored run.

## DOCX image fallback

If a Google image URI expires or returns HTTP 403, export the same source Google Doc as DOCX through the authorized Drive connector. Download the returned export and call attach_docx_image_backup(artifact_id, docx_path, document_id). The tool matches embedded images by surrounding source paragraphs, caches original bytes, reports unresolved matches, and preserves saved source text and authored JSON. Retry finish_draft or upload_asset normally: recovered originals use the existing source-ID cache. Do not pass local/data URIs to upload_asset, guess images by ordinal, or replace missing figures with placeholders. An unrelated heading edit need not invalidate uniquely matched image bytes.

## Progress and problem reports

Explain problems in ordinary language: what failed, how it affects the user's requested result, and the concrete next step. Say "the website could not be reached", "the image download was denied", or "the previous run was left incomplete" rather than using internal labels as the explanation. Keep request IDs, error codes, hashes and field names in optional technical details only when they help troubleshoot. Do not call a problem a generic "blocker" without explaining it. Distinguish the tool's report from independently verified facts, and do not claim completion when review is unfinished.
