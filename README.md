# FiveHive MCP

## Installation for WINDOWS
1. Run the commands in powershell:

If you don't have uv, install it:
```powershell
powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
```

If you don't have python, install it:
```powershell
winget install -e --id Python.Python.3.13
```

In a new powershell window in the directory that it is installed:
```powershell
.\install.ps1 -Targets codex -WebsiteBaseUrl https://www.fivehive.org
```

The script builds and installs everything itself; the tests are only needed after changing the code.

2. Install the Google Drive plugin on codex, or the Google Drive and Google Docs connector on Claude or Google Drive and Google Docs customization for Antigravity. Google for installation guidance.

3. Restart your AI client or reconnect its MCP servers so it loads **fivehive-mcp**. The client starts the MCP automatically over stdio; you do not need to leave a separate terminal running or expose an MCP port.

4. Ask the AI to call `connect_website` if FiveHive is not connected yet (`doctor` tells). Open the returned verification URL, sign in through the normal FiveHive website, review the connection label, and select the courses this connection may access. Your website account must already have **member or admin** access; there is no separate MCP role.

5. Once you approve the connection in the browser, ask the AI to call `exchange_website` with the returned pairing ID. It is needed again only when that connection expires or is removed.


## Other clients and website environments

To detect supported clients and choose where to install, omit `-Targets`:

```powershell
.\install.ps1 -WebsiteBaseUrl https://www.fivehive.org
```

The installer detects Codex, Claude Desktop, and Antigravity configuration locations and asks which targets to register. You can also select `command-only` or provide a custom client's JSON configuration path. Registration support does not imply that every client's Google Drive connector has been tested.

For a separately running development website:

```powershell
.\install.ps1 -Targets codex -WebsiteBaseUrl http://localhost:3000
```

The configured website must have the matching FiveHive import API deployed under `/api/mcp/v1`. Setting its URL does not deploy or start that API. The website, Firebase configuration, and server credentials belong to the separate website deployment.

The installer writes `%LOCALAPPDATA%\fivehive-mcp\config.toml`. Set `website_base_url` there to the intended website. After switching environments, reconnect the MCP and pair with that website again; local and production accounts, content, and connections are separate.

## Porting workflow

Two calls port any number of documents (four when a layout is lost), and a required check follows:

1. `port_documents(subject, unit, documents)` imports, converts, checks and renders every document. A document that needs no judgement is saved as a private draft at once.
   - A document whose headings, bullets, choice letters or answer keys are gone cannot be read by rule. `read_layouts(page)` shows its lines once, numbered and shortened, and `arrange_ports(layouts)` takes their parts back as line numbers. The page is then built from the source's own lines (`fhm/arrange.py`). A layout is refused when it contradicts the text: choices out of order, an answer the source calls incorrect, points that miss the printed total, lines left over. For question sets the MCP first cuts the lines itself by least cost, matches a numbered key, and asks nobody when every check passes.
2. `repair_ports(repairs)` answers the numbered repairs the first call returned, across all documents. Finished documents are saved; rejected replies come back with the reason. Layout is part of this queue: `recheck.py` compares each page with itself and asks one yes-or-no question for every place that breaks the pattern (a question short of a choice, a stray label, a question lost inside an explanation, a choice set unlike the others, a heading left as text). On yes, code makes the edit out of the page's own lines, so the model judges but never rewrites.

3. `read_ports(page)` is the one last check: headings, source lines left out, differences from the source, and the sentences whose math was converted, in plain symbols.
4. `flag_lines(checked, problems)` signs the check off. It turns anything wrong into ordinary repairs, including ranges of lines that must move or split. Until every document is listed in `checked`, the tools keep reporting it as not checked.

The split is deliberate. Notation is settled by code: `fhm/recover.py` reads each paragraph as the cheapest sequence of prose and math (a two-state Viterbi parse), so stray, missing or misspelled delimiters and commands are repaired without a rule per kind of damage. What code cannot know, such as where a missing brace belongs or which choice an explanation supports, becomes a one-line question. Replies are applied only if KaTeX renders them and their values, signs and words match the source (`repairs.py`). `survival.py` checks that every source sentence, exponent and word boundary reached the draft. An intentional restoration must be declared in `changed` and is reported to the user.

Pages are built for what a visitor sees. `fhm/settle.py` counts lists the way Word does and separates headings and picture credits from the text typed with them. `fhm/pairing.py` joins practice questions to a separate solutions section, one to one, only when both sides count up to the same number; otherwise nothing moves and the user is told. Practice that exists only as screenshots is typed by the model from the pictures and reported. A set without a time limit gets the pace of the AP exams, which is also reported.

For Google Docs, call the Drive connector's `fetch` with `download_raw_file=true`, `include_base64=false` and `raw_export_mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document"`, and pass the returned `file_uri` as `source_file`. Only the first document needs a source; those after it use the same file, which is fetched once. Without a tab, `port_documents` lists the tabs; choose them as `"Tab 3"` or by opening line. `google_doc` (a `get_document` response, or the path of a JSON file holding it) is only needed when the export holds a single tab.

Comments never become part of a page. Suggested edits the author has not accepted are left off, and lines that read like a reviewer's note are shown to the model, which decides. Whatever is left off is reported to the user.

### Any AI client

Clients differ in two ways that used to cost documents. Many stop waiting for a tool after about a minute, and many cut long results out of the middle without telling the model (`clients.py`):

- Work that takes longer than 45 seconds goes on in the background. The reply says so, `port_status` waits for the rest, and repeating a call joins the running work instead of importing twice. `FIVEHIVE_MCP_REPLY_SECONDS` changes the limit; `0` waits for as long as it takes.
- The pages of the final read end each part with a word, which the model returns in `flag_lines(seen=...)`. Parts whose words are missing are shown again, and until then the document is not recorded as checked.

Claude Code does neither and is not asked for any of this. A chat that started without the server can use the same tools from its shell: `fivehive-mcp call` lists them, `fivehive-mcp call TOOL arguments.json --chat NAME` uses one. To use a newer checkout at once, without installing it or restarting the client, run the same from there: `uv run --project FOLDER fivehive-mcp call`. It uses the website connection that is already there.

Source errors are preserved and reported, not corrected. Nothing is published: review and publish in the dashboard. `finish_port` is only needed after a later manual edit with `read_draft_text` and `replace_draft_lines`.

Set `FIVEHIVE_MCP_MANUAL_TOOLS=1` for the whole-draft tools (`start_port`, `check_port`, batch edits, finding reviews, source copying, choice crops), or `FIVEHIVE_MCP_LEGACY_TOOLS=1` for those and the old JSON tools. They are off by default because their descriptions cost every session several thousand tokens.

Install [Node](https://nodejs.org) for local KaTeX checks. Without it, brace errors are still found, but other formula errors only appear in the final rendered check.

Setup installs a wheel with locked dependencies, matching Playwright Chromium and the Codex porting skill. It preserves existing configuration; omitting `-WebsiteBaseUrl` retains the configured website. `-SkipBrowser` skips the browser download. Other clients can read `fivehive://porting-skill` and the import-workflow prompt.

```powershell
fivehive-mcp doctor
fivehive-mcp install-browser
```

Browser checks run in a separate headless session and do not control open desktop apps or browsers. A missing browser or unavailable private preview is reported as unverified. Deploy matching website support before updating MCP clients; doctor reports incompatible versions.

## Verification

```powershell
uv sync --locked --extra test
uv run pytest
```

For the opt-in synthetic integration test, run the local website and Firebase emulators first. The test refuses non-loopback website URLs, uses only `demo-aproject`, and removes its own generated records.

```powershell
$env:RUN_FIVEHIVE_E2E = '1'
uv run pytest tests/test_website_e2e.py -s
```

The versioned schemas and advisory rules are also distributed to the website under `src/lib/mcp-contract`. The contract consistency test checks both checkouts when available. Keep those files synchronized when changing the contract; retain private source documents and trial outputs outside Git.
