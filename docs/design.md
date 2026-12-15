# memloft design

This is the design memloft is built to. Issues and pull requests can point at its sections; a change to the design
changes this file in the same pull request.

## What memloft is

memloft does three things with the memories Claude Code keeps:

1. **Backs them up**, so losing a machine doesn't lose what Claude Code learned on it.
2. **Syncs them across the user's machines** through a private git repo that belongs to the user.
3. **Consolidates them:** the same project's memories drift apart on different machines, and memloft brings them back
   together.

## Claude Code first

memloft starts with Claude Code. Other agents can come later, but nothing is built for them now.

Claude Code's auto memory is plain files in `~/.claude/projects/<folder>/memory/`:

- one Markdown note per fact, with frontmatter: `name`, `description` and `type` (Claude Code 2.1.3xx asks for `type`
  under `metadata:`, so memloft has to accept it in either place);
- `MEMORY.md`, an index with one line per note, which loads into every session.

Much of this isn't documented. [How Claude Code behaves](#how-claude-code-behaves) records what was checked and how.

## What is synced

Only files that belong to the user. Files committed in a project are never synced: git already carries those.

| Where | Files |
|---|---|
| Each checkout | `CLAUDE.local.md`, `.claude/settings.local.json` |
| Home folder | `~/.claude/CLAUDE.md`, `~/.claude/settings.json`, each project's auto memory (`~/.claude/projects/<folder>/memory/`) |

Transcripts are never synced.

**`~/.claude/CLAUDE.md` is synced by default,** and a setting turns that off for users whose dotfiles tool already
manages it. The user writes this file, not Claude, but it is where rules that apply to every project belong, and
consolidation needs it to promote a note into such a rule. It syncs as one file, by the [same rules as a
note](#how-a-sync-compares). If it is a link, as some dotfiles tools make it, memloft leaves it alone and says so.

**`CLAUDE.local.md` and `settings.local.json` sync between a project's checkouts,** matched by git remote as its memory
is. `CLAUDE.local.md` syncs by the [same rules as a note](#how-a-sync-compares), and `settings.local.json` [merges key
by key](#settings-files-merge-key-by-key). A checkout is the project's, not memloft's, so:

- **memloft opens no other file there,** and leaves either of these alone in a checkout where it is committed.
- **What memloft creates is hidden from git.** A file that is new to a checkout, such as one from another machine or the
  second version of a conflict, could be committed by the next `git add`. If nothing ignores it yet, memloft first adds
  it to the checkout's own `.git/info/exclude`, which git never commits.
- **Only main checkouts get them,** not worktrees.

### Secrets in settings files

Secret values stay on the machine; the rest of the file syncs. In `settings.json` and `settings.local.json`, memloft
holds back:

- the whole `env` block, whatever is in it;
- any other value that looks like a secret, such as a token inside a permission rule or a hook's command.

`memloft status` names the keys it held back, never their values. A sync leaves the values already on a machine as
they are. Refusing the whole file was the alternative, but then one API key would stop every setting from syncing.

**What looks like a secret:** a key whose name says so (`apiKey`, `authToken`, `Authorization`), and text with a known
token format, a password or token given as an option, a variable or in a URL, or 32 or more letters and digits in a row.
A reference such as `$TOKEN` isn't one. It is a guess that leans towards holding back: a setting held back by mistake
only stays on one machine. It can still miss a secret that looks like ordinary text, so `env` is the place for those.

**How much is held back:** in a list, the one item. Elsewhere the whole setting, such as `statusLine` or one
marketplace, because Claude Code can reject a file where an object has only some of its keys.

## An allowlist

`~/.claude` also holds credentials, so memloft works from an allowlist: only the paths listed above ever leave it.
Anything not on the list stays on the machine, including files Claude Code adds in later versions.

## One memory per project, not per folder

Claude Code names each memory folder after the checkout's path. The same project on another machine, or in another
clone on the same machine, gets a different folder and starts from nothing.

memloft matches folders by the checkout's git remote instead, so every checkout of a project shares one memory.
Worktrees need nothing extra: Claude Code already gives them the main checkout's memory.

**Finding a folder's checkout.** A folder's name can't be turned back into a path, so memloft reads the working
directories its session transcripts record, and takes the one that gives the folder's name. The first one recorded can
be wrong: a session that was moved from another folder starts with the old path. A checkout used only through worktrees
or subfolders has no transcripts in its own folder, so memloft finds it from theirs.

Claude Code deletes old transcripts (after 30 days by default). A folder whose transcripts are all gone can't be
placed this way, and `memloft status` lists it as unknown, unless its checkout turns up in the search below.

**Checkouts Claude Code hasn't opened yet.** memloft searches the folders in the `checkouts.folders` setting for
checkouts, up to four levels down, so a project's notes are there the first time Claude Code opens it. It doesn't look
inside a checkout, in hidden folders or through links. A checkout's memory goes in the folder that exists for it, or
else in one with the name Claude Code will give it. If two projects' checkouts would get the same name (`my-app` and
`my_app`), memloft leaves that folder alone until a transcript says whose it is.

**The project key** is the remote's host, owner and name: `github.com/<owner>/<name>`. It is the same for HTTPS and
SSH, without user name, password, port or `.git`, and in lowercase, since hosts like GitHub take any case. The remote
is `origin`, or the only one there is. A remote on this machine's disk doesn't count, since it means nothing on another
machine. A host alias from `~/.ssh/config` is taken as written, so it only matches machines that use the same alias.

**A checkout with no git remote is left out.** Nothing reliable says it is the same project on another machine, and
matching by folder name could join two unrelated projects. Its memory and personal files stay on the machine, not
backed up, and `memloft status` lists it with the reason. Once it has a remote, the next sync includes it.

## Two layers of consolidation

1. **A mechanical merge on every sync.** No model is involved. A note changed on only one machine takes that change.
   A note both machines changed is flagged for the user, never overwritten. [How a sync
   compares](#how-a-sync-compares) has the rules.
2. **A semantic pass now and then,** run by Claude Code itself: it merges duplicate notes, fixes stale facts and
   settles contradictions. Its changes land as a pull request in the user's repo, and the user reviews them before
   they reach any machine. [The semantic pass](#the-semantic-pass) has the details.

## How a sync compares

Each note is compared three ways: this machine's copy, the memory repo's, and both as they were at the last sync, which
the manifest records. If only one side changed, added or deleted a note, the other side gets the same change. The rest
are conflicts, and a conflict loses nothing:

- **Both sides changed it:** the repo's version keeps the name, and this machine's is kept next to it as
  `<note>.conflict-<hash>.md`, on both sides. The hash comes from the contents, so every machine gives the same version
  the same name. Every machine sees the conflict, and it is over when the second file is deleted.
- **One side deleted it, the other changed it:** the changed version is kept. The machine that found it flags it in its
  manifest until somebody changes or deletes the note again, or [consolidation](#the-semantic-pass) leaves it as it is.

Some rules are there only so that nothing is lost:

- **The manifest is saved last,** after the push. If it were saved before a push that then fails, the next sync would
  take this machine's new notes for notes deleted in the repo. A sync that stops at any point is finished by the next.
- **Each sync starts from what the memory repo holds.** It first makes the working copy match, which drops a commit
  whose push failed. That loses nothing: what was in it came from this machine's files, and is taken from there again.
- **If another machine pushed first,** the push is refused, and the sync starts again from the new state, up to five
  times.
- **One sync at a time on a machine.** The others wait for a lock the system releases when the process ends, so a crash
  can't leave it locked.
- **A note that changes while a sync runs** is left as it is, and the next sync takes it.
- **A memory folder with no notes and no `MEMORY.md`** was deleted or made again, not emptied note by note. Its notes
  come back from the repo; they aren't deleted there.
- **A folder whose files are coming back is marked** with a file called `.memloft-restoring`, from before the first one
  until all of them are there. If the sync is cut short in between, the folder isn't empty any more, and without the
  marker the files still missing would look deleted. While it's there, a sync doesn't use the manifest for this folder:
  it brings back whatever is missing, and where the two sides differ it keeps both versions. So a note deleted in that
  short time comes back too. The same goes for `~/.claude` and for checkouts, where `CLAUDE.md` and `CLAUDE.local.md`
  can have second versions.
- **A missing `~/.claude/CLAUDE.md` comes back** if `~/.claude` is gone, or if every note ever synced is gone from it
  too: then the folder was deleted, and Claude Code may have made it again. Otherwise the user deleted the file, and it
  is deleted everywhere; the memory repo's history still has it.
- **A missing `CLAUDE.local.md` or `settings.local.json` always comes back.** `git clean` and a new clone take them
  away too, and memloft can't tell those from a deletion. To be rid of one everywhere, empty it, or delete it from the
  memory repo.
- **Some files are left out,** on both sides, and reported: links, names Windows can't have, and names that differ only
  in upper and lower case or in how accents are stored, which would overwrite each other on Windows and macOS.

### Settings files merge key by key

`settings.json` and `settings.local.json` are compared the same three ways, but each key on its own, so two machines'
changes to different settings both arrive. Objects are compared key by key all the way down.

- **Lists merge item by item,** such as `permissions.allow`: what either side added is added, and what either side
  removed is removed. The order of the items isn't compared and doesn't sync.
- **A key both sides changed** keeps each machine's own value, and the repo keeps its own. It stays that way, and
  `memloft status` lists it, until the values are the same again. To take the repo's value, delete the key and sync.
- **A key one side deleted and the other changed** keeps the change.
- **The first sync of a machine** has nothing to compare with, so it adds up both sides.

These stay on the machine, and the merge never sees them, so it can't delete or overwrite them on either side:
[secrets](#secrets-in-settings-files), the keys in memloft's `settings.never_sync` setting, and memloft's own hooks. If
memloft's hooks synced, `memloft hooks remove` on one machine would turn automatic sync off on all of them.

A file that isn't a valid JSON object is left out, and so is one that is a link, since writing it would break the
dotfiles tool that made the link. A file that is missing comes back; its keys aren't deleted elsewhere. A file the merge
doesn't change keeps its bytes.

The manifest holds the values themselves for these files, not a hash, since it takes the old values to merge lists. It
has only values that are in the repo too, so no secrets.

## Notes about several projects

Claude Code files every note under the folder its session started in, whatever projects the session worked on. A
`repos:` field in a note's frontmatter lists the projects it is about, by their keys:

```
metadata:
  repos: [github.com/you/app, github.com/you/site]
```

Without the field, a note is about the project it was written in. memloft never adds it or guesses it: that, and moving
a note to another project, is for the user, Claude or consolidation. It is read loosely, as
[Unknown frontmatter](#6-unknown-frontmatter) explains: one value or a list, at the top level or under `metadata:`, and
a remote's URL works as a key.

**The memory repo has the note once,** under its own project. On a sync, the folders of each other project it lists get
a copy. It stays in its own project whether it lists that one or not.

**A copy is called `<note>.from-<project>-<hash>.md`,** such as `build.from-app-1f0c5a7e9b21.md`. The hash is of the
project's key. The name is always the same, so:

- notes called `build.md` in several projects don't get in each other's way;
- a copy is never taken for one of the project's own notes, even if the manifest is lost or a sync stopped halfway.

**A copy is compared with the one note three ways,** like any other, and the manifest records the project it came from.
So an edit to a copy changes the note, and one sync brings that to every folder on the machine that has it. If both
changed, the second version goes next to the note, in the note's own project. Two things differ from a project's own
notes:

- **Deleting a copy doesn't delete the note.** It can mean that the note isn't about this project, or that it's wrong,
  and memloft can't tell which. The copy stays deleted in that folder, and the machine flags it in its manifest, for
  consolidation, until somebody changes or deletes the note or puts the copy back. If it changed and still lists the
  project, the copy comes back. Deleting the note in its own project deletes its copies.
- **A note that no longer lists a project leaves its folders.** The edit can be made in the note or in any copy. A copy
  with that edit in it stays until the next sync: if the push fails, nothing else has the edit.

A copy whose project is neither in the memory repo nor on the machine is left out and reported, since nothing says
where a change to it would go. `init` leaves every copy out: the notes they come from are uploaded from their own
projects.

## The semantic pass

`memloft consolidate` asks Claude Code one question for each project that has something to settle:

- **conflicts:** second versions in the memory repo, of notes, `CLAUDE.local.md` and `~/.claude/CLAUDE.md`;
- **notes one side deleted and the other changed,** and those two files in the same case. Only the manifest of the
  machine that found them knows. If Claude leaves the note as it is, it stays, and memloft takes the flag off in that
  manifest: it isn't a conflict any more, and the next consolidation doesn't ask about it. If the note changed since
  Claude was shown it, the flag stays;
- **notes whose copy was deleted** from the folder of [another project they list](#notes-about-several-projects), which
  only that machine's manifest knows too. Claude also sees that project's notes, which it can't change, to judge whether
  the note belongs there. It can take the project out of the note's `repos:` field or delete the note. If it leaves the
  note, the next sync brings the copy back;
- **likely duplicates:** two notes of one project that share 60% of their words, in their name and description or in
  all of their text. For notes of two projects it is 80% of all their text, since two projects can each have a note
  about the same subject. Two notes about different machines are never duplicates.

The duplicate check only decides whether a project is worth a question. It misses notes that say the same thing in other
words, but Claude sees all of a project's notes once it is asked about any of them.

**Claude Code runs without tools.** memloft puts the project's notes and the user's `CLAUDE.md` in the question, with
only the names of the other projects, and takes back a list of changes: a path, the file's new contents or its deletion,
and a reason. So a note that holds instructions, whoever wrote them, can't make Claude read a file or run a command on
the machine. It runs in an empty folder, without the user's hooks and instructions (`--safe-mode`) and without a
transcript, so it leaves nothing in `~/.claude` and doesn't set off memloft's own hooks. Letting Claude edit the files
itself was the alternative: it would need a shell to delete a note, and permissions to keep it inside the folder.

**memloft makes the changes,** after checking each one. Claude can change or delete only files it was given for that, and add
only notes to projects that are in the memory repo. It can't delete `CLAUDE.md`. If one change isn't allowed, none of that
answer is used, since half of one could delete a note without writing the one it was merged into. A `machine:` field or
Windows line endings that Claude lost are put back.

**Then it opens a pull request,** from a clone of its own, so a sync can run meanwhile. memloft never merges it. It
doesn't start a second consolidation while one is open, since that would propose the same changes again.

## Notes that are true on one machine

Some notes are true on one machine only: "the build runs from the D: drive". A `machine:` field in a note's
frontmatter names the machine it is about, as `machine.name` has it:

```
---
name: build-drive
description: The build runs from the D: drive
metadata:
  type: project
  machine: desktop-2
---
```

The note still syncs to every machine, so the user sees it everywhere. Its line in `MEMORY.md` says which machine it is
about, and that is what keeps Claude from taking it for true elsewhere.

- **The field is read loosely,** since [Claude and Claude Code reshape it](#6-unknown-frontmatter): at the top level or
  under `metadata:`, with one machine or a list of them.
- **memloft puts the field back if it was dropped.** The manifest records the machines each note named at the last
  sync. If this machine's copy has no `machine:` field now, the sync adds it again, under `metadata:`, before it
  compares the note. A field with another value is a change like any other.
- **To make the note true everywhere, leave the field empty** (`machine:`). Removing it looks the same as Claude
  dropping it, so it comes back. Removing it in the memory repo works too, since the user reviews what changes there.

## `MEMORY.md` is rebuilt, never merged

`MEMORY.md` is derived from the notes: one line per note. memloft rebuilds it from the merged notes on every sync
instead of merging the copies from each machine, so it can't conflict or drift from the notes it lists.

A line is `- [name](file.md) — description`, from the note's frontmatter, and the lines are in order of file name, so
every machine writes the same list. A title Claude wrote in the index itself is replaced by the note's name. A note
[about one machine](#notes-that-are-true-on-one-machine) has that first:
`- [name](file.md) — only on desktop-2: description`.

- **Other text in the file stays,** above the list. It isn't in any note, so dropping it would lose it. It stays on
  that machine.
- **The file is written only if it changes,** and never half of it, since a session can read it at any moment.
- **A folder with no notes and no `MEMORY.md` doesn't get one.** A folder whose notes were all deleted keeps an empty
  one, which is how a sync tells the two apart.

## One private repo per user

Each user syncs through a git repo of their own. It is never shared with other users, and memloft refuses to sync to
a public repo.

### Layout

A folder per agent, then a folder per project named after its git remote:

```
memloft.json
claude-code/
  .gitattributes
  home/
    CLAUDE.md
    settings.json
  repos/
    github.com/<owner>/<name>/
      CLAUDE.local.md
      settings.local.json
      memory/
        <note>.md
```

- **`memloft.json` marks the repo as memloft's** and holds the layout's version, `{"layout": 1}`. A memloft that
  doesn't know the version stops instead of guessing.
- **Notes are kept byte for byte** as Claude Code wrote them, except that memloft puts back a `machine:` field Claude
  dropped. memloft's own bookkeeping stays out of them, and `.gitattributes` keeps git from changing their line endings.
- **`MEMORY.md` is not stored,** since each machine rebuilds it from the notes.
- **The settings files are stored without the values held back** as secrets.
- The folder per agent leaves room for other agents without moving anything.
- **The history names the machine, not the user:** each commit's author is `machine.name` with the address
  `memloft@localhost`. So memloft works where git has no name and email set, and a host that blocks pushes showing a
  private email doesn't block it.

### Telling whether the repo is private

memloft asks the host for the repo the way a stranger's git would, over HTTPS with no sign-in. This needs no host's API
and no token.

| Answer | Verdict |
|---|---|
| git's own listing of the repo | public: refused |
| 401, sign in first | private |
| anything else, or no answer | can't tell: refused |

GitHub, GitLab, Codeberg and Bitbucket all answer this way (checked 2026-12-14). They answer 401 for a repo that doesn't
exist too, but then git can't clone it or push to it.

- For an SSH URL, memloft asks the same host and path over HTTPS. A host that only serves SSH, or a host alias from
  `~/.ssh/config`, can't be checked, so it is refused.
- It asks before `init` or `join` changes anything, and again in the one function that pushes, about the URLs git will
  really push to. The user's git settings can make those differ from the one in memloft's settings.

## memloft's own files

memloft keeps its own files on each machine in `~/.memloft`. None of them are synced.

| Path | What |
|---|---|
| `config.toml` | the user's settings |
| `repo/` | memloft's working copy of the memory repo |
| `consolidation/` | a clone of the memory repo, there only while `memloft consolidate` runs |
| `repo.new/` | the working copy while `init` or `join` sets it up; it becomes `repo/` as the last step, so a machine with `repo/` is set up |
| `manifest.json` | what every synced file looked like at the last sync, as a hash for a note and as the synced values for a settings file, the machines each note named, which project each copied note came from, when that was, and with which memory repo |
| `hooks.json` | what the hooks remember between events: when the last pull was, and which notes each open session still has to be told about |
| `lock`, `hooks.lock` | empty files, held while memloft syncs and while it changes `hooks.json` |

Settings are read in three layers, and a later one wins: the defaults that ship in the package, `config.toml`, then
environment variables (`MEMLOFT_<TABLE>_<KEY>`).

## It syncs from Claude Code's hooks

memloft runs from Claude Code's hooks. There is no daemon or background service to install or keep running.

**Push after every turn.** A turn is one message from the user and everything Claude does until it finishes replying.
When it ends (the `Stop` hook), memloft checks for changes to the files it syncs. If there are any, it makes one
commit and pushes it; if not, it uses no network. Pushing on every write (`PostToolUse`) was the alternative, but it
makes many small commits, can push half-finished edits, and misses notes Claude writes through its shell tool. Changes
from a turn that never reached its end are still on disk, and the next sync pushes them.

**Pull when a session starts, resumes or has been compacted** (the `SessionStart` hook fires for all three), **and
during a long session** when the user sends a message (the `UserPromptSubmit` hook) and the last pull was at least
15 minutes ago. A setting changes the 15 minutes. An idle session doesn't pull. A pull that fails counts too, so being
offline doesn't slow every message.

**The check after a turn has to be quick.** Working out what waits to sync asks git about every checkout, which takes
seconds. So memloft first compares the sizes and times of the synced files with how they were when nothing waited, which
takes milliseconds, and looks further only if they differ. It doesn't look at the files in checkouts here, since finding
the checkouts is the slow part: a change to `CLAUDE.local.md` or `settings.local.json` goes with the next push or pull.

**Telling Claude what arrived.** `MEMORY.md` is loaded only [at a few points](#2-compaction), so the hook's answer names
the notes that arrived since. One pull serves every session on the machine, and a push can bring notes in too, when
nothing can be said: an answer to `Stop` would make Claude go on working. So memloft keeps a list of what arrived, and
each session's place in it, and tells a session at its next message. It names the files and doesn't repeat what is in
them. If the list is lost, a session finds the notes at its next compaction. Settings files aren't named: they can hold
secrets, and Claude Code applies them itself.

**The hooks call `memloft` by name,** not by its full path: the line means the same in sh, Git Bash and PowerShell, and
it keeps working when an update moves the program.

## How Claude Code behaves

memloft depends on details of Claude Code that aren't documented. These were checked by experiment, not taken from
docs, so check them again when Claude Code changes in a way that touches memory.

| Question | Windows | macOS | Linux |
|---|---|---|---|
| 1. Is memory loaded before the `SessionStart` hook? | Yes (2.1.325) | No (2.1.345) | Yes in 2.1.325, no in 2.1.347 |
| 2. Is `MEMORY.md` loaded again after compaction? | Yes, read from disk again (2.1.341, 2.1.345) | Yes, read from disk again (2.1.345) | Yes, read from disk again (2.1.347) |
| 3. What if another program changes a note Claude is editing? | Edit and Write refuse until Claude reads it again (2.1.345) | Write refuses; Edit applies if its text still matches (2.1.345) | Write refuses; Edit applies if its text still matches (2.1.325, 2.1.347) |
| 4. How is a path turned into a folder name? | See below (2.1.325) | See below (2.1.345) | See below (2.1.347) |
| 5. Do worktrees share the main checkout's memory? | Yes, reads and writes (2.1.325, 2.1.345) | Yes, reads and writes (2.1.345) | Yes, reads and writes (2.1.347) |
| 6. Are unknown frontmatter fields kept? | Yes, but their shape can change (2.1.345) | Yes, but Claude Code moves them under `metadata:` (2.1.345) | Yes, but their shape can change (2.1.347) |

**Where it was checked:** with the Claude Code versions in the table.

- Windows 11: 2.1.325 (the `claude` command, in print mode, `claude -p`) and 2.1.341 to 2.1.345 (the Claude desktop
  app).
- Linux: Ubuntu 24.04 under WSL 2, with 2.1.347 (the native build) in print mode, and 2.1.325 for questions 1 and 3.
- macOS 27.2.1 (APFS, case-insensitive): 2.1.345, the `claude` command shipped with the Claude desktop app, in print
  mode and in interactive sessions, and the desktop app itself for questions 3 and 6.

**How:** every session writes a transcript to `~/.claude/projects/<folder>/<session id>.jsonl`. It records the cwd,
the system prompt, and each file loaded into context with a timestamp: `MEMORY.md` shows up as an `instructions`
attachment of type `AutoMem`. Claude Code writes these even when the session then fails to sign in, so questions 1,
4 and 5 were answered from the transcripts of short `claude -p` runs in scratch folders. On Windows, question 2 was
answered from transcripts of real sessions on the same machine; on Linux, from a scripted session fed several prompts
through `--input-format stream-json`. Questions 3 and 6 were answered by running the tools and asking Claude.

On macOS, Claude Code ran against a local stand-in for the Anthropic API that logs every request and replies from a
script. The requests show exactly what reached the model and when, and the scripted replies drive tools (Read, Edit,
Write) without a model choosing what to do. Interactive sessions were driven through a pseudo-terminal.

### 1. Hook order

It depends on the version, not the platform.

- **2.1.325** (Windows and Linux) reads `MEMORY.md` before the `SessionStart` hook has finished. On Windows, a hook
  that rewrote `MEMORY.md` finished at 01:49:35.18, and the session's `AutoMem` attachment, logged at 01:49:35.50,
  still held the old index. In a new checkout, where the memory folder starts empty, the first session loaded no
  memory at all. On Linux, with a hook that waits 2 seconds before writing, 2.1.325 also loaded the old index.
- **2.1.347** (Linux) waits for the hook. The same 2-second hook finished at 02:00:47.790, the session loaded the
  index it had just written at 02:00:47.822, and the first session in a new checkout saw the hook's notes.
  Windows wasn't checked on this version.
- **2.1.345** (macOS) waits for the hook too, in print mode and in an interactive session. With a hook that sleeps 12
  seconds before rewriting `MEMORY.md`, and a prompt typed 3 seconds after starting, the first request carried the
  hook's index. A hook that creates `MEMORY.md` in a new checkout works the same way.

So with current versions, notes memloft pulls in `SessionStart` reach the session that is starting. memloft can't
rely on that while older versions are in use: with them the notes only reach the next session, unless the hook also
hands them to Claude Code another way, such as in the hook's own output.

Checked in print mode on Windows and Linux; on macOS, interactive sessions behaved the same as print mode.

### 2. Compaction

Yes. After every compaction, Claude Code attaches `MEMORY.md` again, read from disk at that moment.

- **Windows:** in real sessions where notes were added, the copy attached after each automatic compaction already had
  the new lines.
- **Linux:** a session loaded an index naming codeword A; the index was then changed to B on disk. Without
  compaction, the session kept A to the end and answered A. After `/compact`, the next turn attached the index again
  and Claude answered B. Resuming a session with `--resume` also reads it again.
- **macOS:** the same test in an interactive session. Without compaction, the next turn kept A and added a diff
  showing the change to B. After `/compact`, and after an automatic compaction, the next request carried the index
  read again from disk, B, and no longer had A.

So `MEMORY.md` is not reloaded when it changes, only at these points. Notes memloft pulls in mid-session reach a long
session at its next compaction.

### 3. A note changed on disk

Claude Code notices a file that changed after Claude last read it. What it does depends on the tool:

- **Write** refuses everywhere it was checked: "File has been modified since read, either by the user or by a
  linter. Read it again before attempting to write it." Claude then reads the file again and works from the new copy.
- **Edit** refused the same way on Windows, in the desktop app. On Linux, in the `claude` command (2.1.325 and
  2.1.347), it applied the edit if the text it replaces was still there, kept the other program's change, and told
  Claude: "the file had been modified on disk since you last read it — the edit applied cleanly, but the file
  contains other changes not in your context." macOS (2.1.345) did the same, both in the `claude` command and in the
  desktop app. So the difference isn't the desktop app: Windows refuses where macOS and Linux apply the edit.

Either way, a change memloft makes isn't silently overwritten by these tools. Two gaps remain: the check can't cover a
change made between it and the write itself, and commands Claude runs through its shell tool (`sed -i`, `cat >`)
aren't checked at all. memloft still compares a note against what it last synced before overwriting it.

### 4. Folder names

Every character of the checkout's absolute path that isn't an ASCII letter or digit becomes `-`:

| Path | Folder |
|---|---|
| `C:\Users\you\git\app` | `C--Users-you-git-app` |
| `C:\…\café-ü` | `C--…-caf---` (each non-ASCII letter is one `-`) |
| `C:\…\e😀x` | `C--…-e--x` (a character outside the Basic Multilingual Plane is two `-`, one per UTF-16 unit) |
| `/home/you/git/app` | `-home-you-git-app` |
| `/tmp/app` on macOS | `-private-tmp-app` (the path is resolved first, see below) |

The rule is the same on Windows, macOS and Linux, including for non-ASCII names and long paths.

- **Long paths:** a name over 200 characters is cut to 200 and followed by `-` and a short hash, such as
  `…bbbbbbbb-86bhao` (207 characters). The hash isn't documented. For the four long paths it was checked on (two on
  macOS, two on Windows with 2.1.325, three of them non-ASCII), it matched Java's `String.hashCode` over the path's
  UTF-16 code units, made positive and written in base 36. memloft can compute names with that, but since it isn't
  documented, it also finds folders by the 200-character prefix.
- **Path resolution on macOS:** the path is resolved before it's turned into a name. Symlinks are followed, so
  `/tmp/app` gives `-private-tmp-app`; letter case is the case on disk, so `cd ~/Git/app` into a folder named `git`
  uses `-Users-you-git-app`; and Unicode is normalized to NFC, so the composed and decomposed spellings of `résumé`
  both give `r-sum-`.
- **Path resolution on Windows** (2.1.325): junctions are followed, but letter case stays as it was typed. A session
  started in `real\APP` got `…-real-APP` though the folder on disk is `Real\app`, so memloft compares names there
  without regard to case.
- **Letter case:** on Linux, `plain` and `Plain` are different folders, and they get different memory folders. On
  macOS's default case-insensitive disk, they're the same folder and get one memory folder.
- **One checkout seen from Windows and WSL** gets two folders: `C:\Users\you\git\app` is `C--Users-you-git-app`
  on Windows and `/mnt/c/Users/you/git/app` is `-mnt-c-Users-you-git-app` in WSL. Matching by git remote joins them.
- **Drive letter case:** a session started in `c:\…` (the cwd recorded in lowercase) used the same `C--…` folder as
  one started in `C:\…`. But this machine also has a `c--Users-…` folder made by an older version in February 2026,
  so memloft has to treat names that differ only in the drive letter's case as the same folder.
- **Names are lossy:** `my-app`, `my_app` and `my app` in the same parent all map to `my-app`. This is one more reason
  memloft matches projects by git remote, not by folder name.

### 5. Worktrees

Yes. A session in a worktree made with `git worktree add`, outside the main checkout, loaded the main checkout's
`MEMORY.md`, and its system prompt pointed it at the main checkout's memory folder for writing. Its transcript still
went to a folder named after the worktree's own path, which got no `memory` folder. The same holds for the desktop
app's worktrees under `.claude/worktrees/`, on Linux, and on macOS.

So memloft uses the main checkout's path (git's common directory) for memory, and can't use a transcript's folder to
find a session's memory.

**Subfolders** work the same way. A session started in a folder inside a checkout keeps its transcript in a folder named
after that path, and its system prompt points to the memory folder of the checkout's root. Checked on Windows only
(2.1.325, print mode).

### 6. Unknown frontmatter

Claude kept fields it doesn't use. On Windows, in two runs on notes with `repos:` and `machine:` fields, by a fresh
Claude (Opus 5.5) given no hint that the fields mattered:

- Asked to update an out-of-date note, it left the frontmatter exactly as it was.
- Asked to merge two notes, it kept both fields but changed `machine:` from one value to a list of both machines'
  values (`[desktop-2, laptop-7]`).

The same two tasks gave the same results on Linux (2.1.347, Opus 5.5 through `claude -p`): the update left the
frontmatter alone, and the merge turned `machine:` into `[laptop-7, desktop-2]`.

On macOS (2.1.345), Claude Code itself rewrites the frontmatter of a note in a project's memory folder whenever
Claude edits or writes it, whatever the model does. Checked with scripted Edit and Write calls in the `claude` command,
and seen on a note written in the desktop app:

- every key other than `name` and `description` moves under `metadata:`, value kept: a top-level `repos:` becomes
  `metadata.repos`;
- it adds `metadata.node_type: memory`, `metadata.originSessionId` and `metadata.modified`, and the last two change on
  every write;
- the YAML is written out again, so quoting and layout can change, and a blank line follows the frontmatter;
- a Write whose new text leaves a field out drops it: nothing is carried over from the old file.

The same Edit on a note outside a memory folder left its frontmatter exactly as it was. The Windows and Linux runs
above don't say whether their notes were in a memory folder, so whether Claude Code does this there too wasn't
checked.

So memloft's fields survive Claude's rewrites, but not always in the shape memloft wrote them. memloft has to read
them loosely (a value or a list, at the top level or under `metadata:`), should write its own fields under
`metadata:`, and must not depend on them for anything a lost field would break. It also leaves `originSessionId` and
`modified` out when it compares two copies of a note, or every write would look like a conflict. The model's part is
behavior from four samples, not a guarantee.
