# File output

Create a downloadable text or code file only when the user explicitly asks to
create a supported named file. Use a single complete fenced code block as the
file content. Never execute generated code or write it to the bot host. Files
are sent directly to Telegram from bounded in-memory bytes. Multiple blocks,
truncated responses, unsafe filenames and unsupported extensions are rejected.
For a named ZIP request, accept one structured JSON block with up to 10
validated relative text/code file paths; produce the archive in memory under
strict file count and size limits. Never execute the files. This is not an
execution sandbox. Python and JSON files receive syntax-only parsing and the
attachment reports a warning if parsing fails; this never executes code and is
not a test or security guarantee. Other languages are not checked. Users should
review generated code before running it.

This document describes the existing fixed skill; the model cannot load new
skills, access arbitrary paths, or grant itself permissions from this file.
