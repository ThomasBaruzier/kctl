# kctl

Archive your Keimyung University CTL courses for offline reading and search.

kctl saves course pages and attachments, extracts supported documents, runs
English OCR, and produces one searchable text file per course. Original
attachments are kept alongside the extracted content.

## Quick start

Requires Python 3.12 or 3.13, [uv](https://docs.astral.sh/uv/), and Linux or
another supported POSIX system.

From the project directory:

```sh
uv sync
cp .env.example .env
chmod 600 .env
uv run kctl
```

kctl reuses a saved session when possible. Otherwise, it prompts for your
student ID and password in an interactive terminal. To supply credentials
without prompting, set `KCTL_STUDENT_ID` and `KCTL_PASSWORD` in `.env`.

The example configuration includes the certificate settings needed for CTL.
Normally, these do not need editing.

## Update your archive

Running kctl without a command downloads, processes, and exports your courses
into `dump/`. Run it again to update the archive; unchanged results are reused.

Submission files and inline submission images are excluded by default. To
include them:

```sh
uv run kctl sync --include-submissions
```

Choose another archive directory or select a course by its CTL ID:

```sh
uv run kctl sync ./semester
uv run kctl sync --course COURSE_ID
```

Repeat `--course` to select several courses. Archive directory and course
selection also work with `process` and `export`.

## Read and search

| Location | Contents |
| --- | --- |
| `dump/extracted/` | One searchable TXT file per course |
| `dump/documents/index.md` | Navigation for saved pages and original files |
| `dump/.ctl/` | Internal archive state; do not edit |

Each course TXT ends with **Extraction notes** describing any known gaps.
OCR and document conversion can miss or misread content, so consult the
originals for important details.

## Commands

| Command | Purpose |
| --- | --- |
| `uv run kctl sync` | Download, process, and export courses |
| `uv run kctl process` | Process downloaded files and export, entirely offline |
| `uv run kctl export` | Rebuild TXT exports without rerunning conversion |
| `uv run kctl status` | Check whether your session is signed in |
| `uv run kctl login` | Reuse your session or sign in |
| `uv run kctl logout` | Sign out remotely and remove saved local login state |
| `uv run kctl forget` | Remove saved local login state without contacting CTL |
| `uv run kctl --help` | Show available commands and options |

You can also use `./run.sh` in place of `uv run kctl`.

### Optional network interface

On Linux, select an interface for login, course retrieval, and downloads:

```sh
uv run kctl --interface wlan0 sync
```

Without this option, kctl uses normal system routing. The selection applies
only to that command, with no unbound fallback. DNS still uses the system
resolver, and existing routing and firewall rules still apply.

## Partial results and recovery

A partial result means available content was saved with limitations. Exit
status `3` can reflect extraction limitations even when every download
succeeded. Review the course TXT's Extraction notes for details.

After an interruption, rerun the command. Older usable output may be retained
when a new conversion is incomplete; missing or damaged inputs can prevent
an export from being replaced. Do not delete the archive or use `--force`
just to clear warnings.

If CTL's certificate chain changes, update `KCTL_INTERMEDIATE_PEM` and
`KCTL_INTERMEDIATE_SHA256` together from a trusted source. Existing `.env`
files are not updated automatically.

## Privacy

Keep `.env`, your archive, and saved login state private. They may contain
credentials, grades, feedback, and submitted work. Use a separate archive
for each account.

`forget` does not delete your archive or `.env`. A fresh login or remote
logout may affect other university sessions. Selecting a direct interface
may take university traffic outside your VPN; HTTPS remains enabled.

## Development

Install development dependencies, run the tests, and check patch whitespace:

```sh
uv sync --group dev
uv run python -m pytest
git diff --check
```

Test changes against both supported Python versions before release.
