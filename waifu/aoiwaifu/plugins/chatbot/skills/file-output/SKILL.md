# File output

Create a downloadable text or code file only when the user explicitly asks to
create a supported named file. Use a single complete fenced code block as the
file content. Never execute generated code or write it to the bot host. Files
are sent directly to Telegram from bounded in-memory bytes. Multiple blocks,
truncated responses, unsafe filenames and unsupported extensions are rejected.
Users should review generated code before running it.

This document describes the existing fixed skill; the model cannot load new
skills, access arbitrary paths, or grant itself permissions from this file.
