# slate

A board for ideas kept as markdown files in your git repos. It shows one repo at a time,
reads the files fresh, only ever adds items to a backlog, and only listens on your own computer
(other devices can reach it only if you set that up, see below).

## Run

    uv run slate                          # http://localhost:8420/slate

Add your repos under Settings on the page, or list them in `config.yaml` (see
`config.example.yaml`). Settings only accepts folders in your home directory.

`--port` and `--config` change the port and the config file. Changes to the config and
to your files show up within a few seconds, without a restart.

To keep it running, also after a reboot, use the systemd service in
[slate.service](slate.service); the commands are at the top of that file.

To open it from your other devices with Tailscale, add the computer's tailnet name to
`hosts:` in `config.yaml`, restart Slate, and run:

    tailscale serve --bg --set-path=/slate http://127.0.0.1:8420/slate

## What it reads

| file | contents |
|---|---|
| `<name>.md` | the spec |
| `<name>.notes.md`, `.research.md`, `.plan.md` | the idea's other documents |
| `INDEX.md` | optional: `- <name> -- <status> -- <summary>` lines, under `## Ideas` if there is one |
| `backlog.md` | `- ` items under `## ` headings |
| `_template.md`, `README.md` | ignored |

The timeline comes from `- YYYY-MM-DD: ...` lines under `## Log` or `## Decisions log`.

Statuses: benched, researching, researched, draft, approved, in progress, done, dropped.
A status is read from the first place that has one:

1. a header at the top of the main file (the spec, or the notes if there is no spec):

       ---
       status: in progress
       summary: one sentence
       repos: [my-repo, other-repo]
       ---

2. the idea's line in `INDEX.md`
3. a `Status: ...` line above the first section of the main file

An idea waits for you when it is `researched` or `draft`, or when its header has
`waiting: what you have to do` (or a `Waiting: ...` line stands under the title).
`Waiting: nothing` turns that off. Progress is the ticked `- [ ]` lines under
`## Acceptance checks`, shown while an idea is approved or in progress.

"Add to backlog" is the only thing that writes to a repo: it adds one line to
`backlog.md`, under the group you choose, and leaves the change uncommitted.

An idea that names another project in `repos` (or in a `Repos:` line) also shows on that
project's board. Anything that can't be read, or places that disagree, show as a warning.

## Test

    uv run pytest
