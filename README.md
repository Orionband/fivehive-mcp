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
uv sync --extra test
uv run pytest tests
uv build
.\install.ps1 -Targets codex -WebsiteBaseUrl https://www.fivehive.org
```

2. Install the Google Drive plugin on codex, or the Google Drive and Google Docs connector on Claude or Google Drive and Google Docs customization for Antigravity. Google for installation guidance.

3. Restart your AI client or reconnect its MCP servers so it loads **fivehive-mcp**. The client starts the MCP automatically over stdio; you do not need to leave a separate terminal running or expose an MCP port.

4. Ask the AI to call `auth_status`, then `connect_website` if FiveHive is not connected. Open the returned verification URL, sign in through the normal FiveHive website, review the connection label, and select the courses this connection may access. Your website account must already have **member or admin** access; there is no separate MCP role.

5. Once you approve the connection in the browser, ask the AI to call `exchange_website` with the returned pairing ID, then check `auth_status` again. 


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

## Review workflow

For Google Docs, use the Drive connector's `fetch` with `download_raw_file=true`, `include_base64=false`, and `raw_export_mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document"`. Pass the returned `file_uri` to `start_port` as `source_file`. The MCP downloads in chunks, verifies the complete DOCX, and caches it for reuse. Ordinary Drive exports have a 10 MB limit. For multi-tab documents, also supply `google_doc` and the exact tab title: the selected tab supplies the text, while the DOCX supplies its original images. Reuse the returned `sourcePath` as `docx_path` for later tabs.

MCP saves ordinary articles, tests and FRQs in the selected course and unit. Review and publish them using the normal dashboard editors and visibility controls. Quality findings, including confirmed errors and incomplete verification, are advisory. The agent reports them in client chat. It must not claim source fidelity from a schema pass or an HTTP success.

For a timed benchmark, measure from initial source retrieval through final reporting, including retries and browser checks. `port_status` reports successful source import through the last recorded job step; that excludes fetching/setup and is not the full benchmark duration. Legacy explicit timer tools remain available with the legacy tool surface.

Use `start_port`, a short structural pass over the complete converter draft, one `check_port`, targeted corrections, then `finish_port` directly (it includes local validation). Original source text is cached in `source.txt`; `read_source_text` avoids repeated Drive calls. `reference.md` is the converted baseline. Use native file patches or `replace_draft_lines` for long math edits. Literal batches save matched edits and report unmatched items; `atomic=true` preserves all-or-nothing behavior. `review_port_findings` records evidence-backed reviews together; confirmed content changes cannot be waived. Reports are complete and readable without rerunning checks. Browser verification and saved readback remain required. Wide source-table phone layout notes are disclosed without another stage; image, syntax, hydration and content errors remain actionable. There is no arbitrary timeout or retry cap.

`start_port` reports previously approved settings and cached source-image paths with pixel dimensions. Preserve composite choice figures unless splitting was explicitly requested. Draft reads default to 500 lines, and local reports include complete editable fields for batch corrections. Scoped preview checks return an authenticated screenshot and identify missing words. Review-note changes reuse visual evidence only after saved-copy, renderer and asset-identity checks; changed content or assets still require fresh verification.

For subsequent tabs, `start_port(source_job=first_job, tab=exact_title, ...)` reuses the exact source snapshot and cached DOCX without resending the full document. Fetch a fresh source if it changes. The old JSON authoring tools are available only with `FIVEHIVE_MCP_LEGACY_TOOLS=1`.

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
