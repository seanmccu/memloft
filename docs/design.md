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

memloft started with Claude Code, and does the most for it. It also syncs the files of [Copilot CLI](#copilot-cli), for
those who turn it on when they set a machine up, or with the setting `sync.agents`. Others can follow: each gets a [place in the memory
repo](#adding-to-the-layout).

Claude Code's auto memory is plain files in `~/.claude/projects/<folder>/memory/`:

- one Markdown note per fact, with frontmatter: `name`, `description` and `type`, which Claude Code 2.1.3xx asks for
  under `metadata:` (memloft reads only the first two);
- `MEMORY.md`, an index with one line per note, which loads into every session.

Much of this isn't documented. [How Claude Code behaves](#how-claude-code-behaves) records what was checked and how.

## What is synced

Only files that belong to the user. Files committed in a project are never synced: git already carries those.

| Where | Files |
|---|---|
| Each checkout | `CLAUDE.local.md` |
| Home folder | `~/.claude/CLAUDE.md`, the user's [rules](#rules) in `~/.claude/rules/`, the `SKILL.md` of each of the user's [skills](#skills) in `~/.claude/skills/`, each project's auto memory (`~/.claude/projects/<folder>/memory/`, including its `.md` notes in folders inside it, at any depth) |
| Home folder, with [Copilot CLI](#copilot-cli) on | `~/.copilot/copilot-instructions.md`, the `.instructions.md` files in `~/.copilot/instructions/`, and the skills in `~/.copilot/skills/` and `~/.agents/skills/` |
| Home folder, with [skills shared](#sharing-skills-between-agents) | the skills in `~/.claude/skills/` and `~/.agents/skills/`, as one set |

Transcripts are never synced.

**`~/.claude/CLAUDE.md` is synced by default.** The user writes this file, not Claude, but it is where rules that apply
to every project belong, and consolidation needs it to promote a note into such a rule. It syncs as one file, by the
[same rules as a note](#how-a-sync-compares). If it is a link, as some dotfiles tools make it, memloft leaves it alone
and says so.

**One setting, `sync.instructions`, turns `CLAUDE.md`, rules and skills off together,** for users whose dotfiles tool
copies them instead of linking them, or who don't want them in the memory repo. A setting for each was the alternative,
but they would all be turned off for the same reason.

**The user turns each agent on,** with the setting `sync.agents`. Its default is only `claude-code`, so an update that
can sync another agent doesn't upload files the user never agreed to. `init` and `join` [ask](cli.md#which-agents) about
each other agent on the machine, so a user doesn't have to know the setting. Turning an agent on wherever it is used was
the alternative, but then its files would be uploaded before the user had looked for secrets in them. Without a terminal
nobody can answer, so a script only gets Claude Code, unless it names others with `--agents`, and shares nothing unless
it says so with `--across-agents`. `init` and `join` write the answer to `sync.agents` and `sync.across_agents` in
`config.toml`, also when it is only the default, so that a later version with other defaults doesn't change what a
machine syncs. A setting the file or an environment variable has already is left as it is. With `sync.instructions`
`false` they ask nothing, since all memloft syncs of another agent, and `~/.agents/skills`, are instructions and skills.

memloft leaves the files of an agent that is off alone on both sides, and keeps what the manifest has of them. So turning
it off doesn't look like deleting everything, and once it is on again, the next sync goes on from the last one. Its hooks
do nothing either. They don't even note that they looked, since what changed in the meantime would then wait for another
change.

**`CLAUDE.local.md` syncs between a project's checkouts,** matched by git remote as its memory is, by the [same rules as
a note](#how-a-sync-compares). A checkout is the project's, not memloft's, so:

- **memloft opens no other file there,** and leaves this one alone in a checkout where it is committed.
- **What memloft creates is hidden from git.** A file that is new to a checkout, such as one from another machine or the
  second version of a conflict, could be committed by the next `git add`. If nothing ignores it yet, memloft first adds
  it to the checkout's own `.git/info/exclude`, which git never commits.
- **Only main checkouts get it,** not worktrees.

### Settings files

**Claude Code's settings aren't synced,** neither `~/.claude/settings.json` nor a checkout's
`.claude/settings.local.json`. memloft only adds its own hooks to the first, and takes them out.

- **They aren't memories:** they say how Claude Code runs, not what it learned.
- **They can hold secrets,** in `env`, but also in a permission rule or in the URL a hook posts to. memloft could only
  guess which values those are.
- **Their hooks run by themselves,** so whoever can write to the memory repo could run a command on every machine.
- **The approvals in `settings.local.json`** are mostly for one command or name a local path. Synced, they would apply
  on every machine, also where the user would have said no.

Merging `settings.json` key by key and holding back what looked like a secret was the alternative, and memloft did that
before its first release. A setting to turn it on would have kept all of that code for few users. It can still be added
later. A `settings.json` that is in the memory repo from then stays there, and memloft leaves it alone.

### Rules

A personal rule is an `.md` file in `~/.claude/rules`, or in a folder in it. Rules do the same job as `CLAUDE.md`, split
into files, so they sync by the [same rules as a note](#how-a-sync-compares). memloft takes the files that [Claude Code
loads](#8-which-rules-are-loaded), in folders of any depth. A rule can be called `MEMORY.md`: it isn't an index here.

- **The second version from a conflict is next to the rule,** as for a note. Claude Code loads it as a rule too, so
  until the conflict is settled, Claude reads both. They can contradict each other, but neither machine's change is
  lost. Keeping it where Claude Code doesn't look was the alternative: then this machine's change would stop working.
- **Nothing is read or written through a link.** A rule that is a link is left alone on both sides, and so is every rule
  in a folder that is one, under any spelling of its name that Windows or macOS takes for the same. If `~/.claude/rules`
  itself is a link, none of the rules are synced.
- **Two folders whose names look alike,** such as `work` and `Work`, are left out with all that is in them, since some
  systems would make them one. Renaming a folder from one to the other works.

### Skills

A personal skill is a folder in `~/.claude/skills`, with a `SKILL.md` and any other files its steps need. memloft syncs
the skills that are only a `SKILL.md`, by the [same rules as a note](#how-a-sync-compares). It does so by default, with the
same setting as `CLAUDE.md`.

**A skill with other files isn't synced.** Half of one could be worse than none, since its steps could call a script that
isn't there. Syncing whole skills would need more: a sync runs by itself, so a script would reach every machine without
anybody looking at it; a script can hold a secret; and a folder would have to arrive and be deleted as one.

- **It is left alone as a whole,** on both sides, and so is a skill that is a link. Nothing is written in its folder, not
  even the second version from a conflict. The same goes for one that has other files in the memory repo.
- **Once it is only a `SKILL.md` again,** it is compared with the last time it synced, so a change or deletion made
  elsewhere in the meantime arrives then, or is a conflict.
- **Files nobody put there don't count:** `.DS_Store`, `Thumbs.db`, `desktop.ini`, and what a memloft that was cut off
  left.
- **On Windows, a junction is a link too.** Python reports one as an ordinary folder.
- **If `~/.claude/skills` itself is a link,** none of the skills are synced.

**A folder without a `SKILL.md` isn't a skill,** so memloft neither syncs nor reports it. Claude Code keeps folders of its
own there: `synced/`, for skills it downloads, and `.trash/`.

### Copilot CLI

GitHub Copilot CLI has the user's instructions and skills in files, in `~/.copilot`. They sync by the [same rules as a
note](#how-a-sync-compares).

- **Its memories aren't synced.** Copilot Memory belongs to a repository or to the user's GitHub settings, so it isn't
  tied to a machine. There is no documented way for a user to export it either, so memloft can't back it up.
- **Each agent syncs with itself,** but for [skills, if the user shares them](#sharing-skills-between-agents).
  `copilot-instructions.md` isn't kept the same as `CLAUDE.md`.
- **The files in `instructions/` sync as [rules](#rules) do,** but only those Copilot CLI loads, whose names end in
  `.instructions.md`. The second version from a conflict ends in `.conflict-<hash>.md`, which it [doesn't
  load](#3-which-files-are-loaded).
- **`~/.agents/skills` belongs to no agent.** Several read it, so it has a folder of its own in the memory repo, and
  syncs once an agent that reads it is on and used on the machine.
- **memloft doesn't create `~/.copilot`.** Without it, Copilot CLI isn't used on the machine, and nothing of it is synced
  there.
- **All of it is instructions,** so `sync.instructions = false` turns all of it off.
- **`settings.json` and `providers.json` aren't synced,** for the same reasons as [Claude Code's
  settings](#settings-files). The second keeps API keys as plain text.

**A folder that was made again gets its files back.** If somebody deletes `~/.copilot` and Copilot CLI makes it again,
it must not look as if the user had deleted their instructions, or they would go on every machine. So memloft leaves a
small file called `.memloft-synced` in `~/.copilot` and `~/.agents`, and in `~/.claude` too, once files there have
synced. If that file is gone, the folder is compared as on a first sync, which deletes nothing. The other ways to tell
were worse: the folder's number on the disk, since Linux can give it to the next folder, and bringing everything back
whenever all of it is gone, since a user with one file could then never delete it.

**In `~/.claude`, a missing `.memloft-synced` counts only once there was one.** memloft 0.2.0 left none there, and told
a folder that was made again only by its notes, which were all gone. But one new note, saved before the next sync, was
enough to hide that, and the old files were deleted on every machine. Now the manifest records that the file is there.
Until it does, on the first sync after an update or where the file can't be written, the old rule holds. Taking every
`~/.claude` without the file for a new one was the alternative, but then the update would have made a conflict of each
change that waited for that sync.

### Sharing skills between agents

Nearly every coding agent reads the user's skills from `~/.agents/skills`, and Claude Code only from `~/.claude/skills`.
With `sync.across_agents = ["skills"]`, memloft keeps the two the same.

- **Both sync with `shared/home/skills`** in the memory repo, as two checkouts of one project share their notes there. So
  a change or deletion in one reaches the other in the same sync, by the [same rules as a note](#how-a-sync-compares). A
  place for each agent in the repo was the alternative, but then one conflict would show up twice.
- **Links instead of copies** were an alternative too. On Windows, making one takes a special permission, and memloft
  leaves links alone.
- **`claude-code/home/skills` stays as it was** in the memory repo. A machine that doesn't share, or has an older
  memloft, goes on with it. If sharing deleted it, those machines would take that for the user deleting every skill.
- **Turning it on compares the two as on a first sync,** which deletes nothing. Two skills that have the same name and
  differ are a conflict.
- **It is off by default,** since it writes into a folder the user filled for one agent. An update shouldn't start that.
  `init` and `join` ask, as about [each agent](#what-is-synced), when Claude Code and another agent are both used on
  the machine. `join` also asks when another machine shares already. The answer goes in `sync.across_agents`.
- **The setting is each machine's own,** like the others. If only some machines share, their skills drift apart. So a
  machine that shares has a file of its own in `shared/across-agents/` in the memory repo, named for `machine.name`,
  and `memloft status` warns on a machine that doesn't share while another does. A file of its own, since two machines
  writing one list at once would conflict. A machine that stops sharing deletes its file. One that is renamed leaves the
  old one behind, and with it the warning on the others: delete it from the repo then.
- **It doesn't depend on which other agents memloft syncs.** Others, such as Codex and Cursor, read `~/.agents/skills` too.
- **`skills` covers `~/.agents/skills` and Claude Code's own skills, nothing else.** An agent's own folder only takes
  part if the agent doesn't read `~/.agents/skills`, as Claude Code doesn't. An agent that memloft supports later and
  that doesn't read it either gets a value of its own in `sync.across_agents`, which the user turns on. It never joins
  `skills` by an update: that would merge its skills into the shared ones for every user who shares already. Each
  machine's file in `shared/across-agents/` lists the values it shares, so that other machines can tell which.
- **`~/.copilot/skills` isn't shared.** If a skill of the same name is in `~/.agents/skills` too, Copilot CLI 1.0.112
  loaded the one in `~/.copilot/skills`.
- **Only skills are shared.** Files such as `CLAUDE.md` and `copilot-instructions.md` mix what holds for every agent with
  what is for one. Rules have a format of their own in each agent, and not every agent has them. Claude Code's notes
  would go to the company behind the other agent's model, and Copilot's memories can't come back the other way.

**A skill can do more in Claude Code than in the agent it was written for.** Claude Code runs a command written
in backticks after a `!` while it loads the skill, and `allowed-tools` lets the skill use tools without asking. Copilot CLI
1.0.112 showed its model such a command as text. memloft shares these skills like any other: they are the user's own, and
Claude Code's skills use both on purpose.

## An allowlist

`~/.claude` and `~/.copilot` also hold credentials, and other tools put files in `~/.agents`, so memloft works from an
allowlist for each of the three folders: only the paths listed above ever leave them. Anything not on the list stays on the machine, including files the agent adds in later
versions.

## One memory per project, not per folder

Claude Code names each memory folder after the checkout's path. The same project on another machine, or in another
clone on the same machine, gets a different folder and starts from nothing.

memloft matches folders by the checkout's git remote instead, so every checkout of a project shares one memory.
Worktrees need nothing extra: Claude Code already gives them the main checkout's memory.

**A note belongs to one project,** the one whose folder it is in. Claude Code files every note under the folder its
session started in, so a note can end up in the wrong project: move its file to the other project's folder, or ask
Claude to, and the next sync does the same on every machine. A note that is true in every project belongs in
`~/.claude/CLAUDE.md`, and one that is about two projects can be in both, as two notes. memloft doesn't keep those the
same. It could copy a note to every project it lists, but that took many rules for a rare case.

**Finding a folder's checkout.** A folder's name can't be turned back into a path, so memloft reads the working
directories its session transcripts record, and takes the one that gives the folder's name. The first one recorded can
be wrong: a session that was moved from another folder starts with the old path. A checkout used only through worktrees
or subfolders has no transcripts in its own folder, so memloft finds it from theirs.

Two projects' checkouts can give one folder its name, when their paths differ only in what Claude Code turns into `-`:
`~/git/my-app` and `~/git/my_app`, or `acme/api` and `acme-api`. A session in either then writes into the same folder,
and nothing says which project its notes are for. If the paths recorded for a folder that give its name belong to two
projects' checkouts, memloft leaves the folder alone, on this machine and in the memory repo, and `memloft status`
lists it with the reason. Notes that already reached the memory repo under both projects stay there until the user
deletes them.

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

**A project whose key Windows can't have as folders is left out,** on every system: one called `aux` or `con`, say. git
on Windows can't check out a repo with such a folder in it, so one project would stop all syncing there. Storing it
under another name was the alternative, but these names are rare.

## Notes in the user's Claude account

Claude Code can keep a project's notes in the user's Claude account ("cloud memory for local sessions") and move the
local memory folder away. memloft can't read them there.

**memloft then skips that project's notes and warns.** Without that, the folder looks deleted, and a sync writes the old
notes back, where Claude doesn't read them. Only warning was the alternative, but the old notes would keep coming back.
Nothing changes on either side, and the manifest keeps what it has. So once the notes are local again, the next sync goes
on from the last one, with what changed in the account. The project's `CLAUDE.local.md` is in the checkout and syncs on.

**The warning comes with every sync, and when a Claude Code session starts,** but not after every turn: it stays true until the user
does something about it. It names the projects and says how to turn cloud memory off.

How memloft can tell is [below](#9-notes-in-the-users-account).

## Two layers of consolidation

1. **A mechanical merge on every sync.** No model is involved. A note changed on only one machine takes that change.
   A note both machines changed is flagged for the user, never overwritten. [How a sync
   compares](#how-a-sync-compares) has the rules.
2. **A semantic pass now and then,** run by a coding agent the user already has, Claude Code or Copilot CLI: it merges duplicate notes, fixes stale facts and
   settles contradictions. Its changes land as a pull request in the user's repo, and the user reviews them before
   they reach any machine. [The semantic pass](#the-semantic-pass) has the details.

## How a sync compares

Each note is compared three ways: this machine's copy, the memory repo's, and both as they were at the last sync, which
the manifest records. Notes in folders inside a memory folder are compared the same way, at any depth. If only one
side changed, added or deleted a note, the other side gets the same change. The rest are conflicts, and a conflict
loses nothing:

- **Both sides changed it:** the repo's version keeps the name, and this machine's is kept next to it, in the same
  folder, as `<note>.conflict-<hash>.md`, on both sides. The hash comes from the contents, so every machine gives the
  same version the same name. Every machine sees the conflict, and it is over when the second file is deleted.
- **One side deleted it, the other changed it:** the changed version is kept. The machine that found it flags it in its
  manifest until somebody changes or deletes the note again, or [consolidation](#the-semantic-pass) leaves it as it is.

Some rules are there only so that nothing is lost:

- **The manifest is saved twice.** What this machine sends is only in it after the push. If it were saved before a push
  that then fails, the next sync would take this machine's new notes for notes deleted in the repo. What came from the
  repo is saved before the push. Otherwise, after a push that failed, a note that had arrived would look changed on this
  machine, and be a conflict once another machine changes it again. A sync that stops at any point is finished by the
  next.
- **Each sync starts from what the memory repo holds.** It first makes the working copy match, which drops a commit
  whose push failed. That loses nothing: what was in it came from this machine's files, and is taken from there again.
- **If another machine pushed first,** the push is refused, and the sync starts again from the new state. It tries
  five times in all.
- **A fetch or push that gets no answer in 20 seconds is stopped,** with the programs git started for it, such as ssh.
  Without a limit, a memory repo that doesn't answer would hold up every session start until the agent gives up on the
  hook. The sync then fails without trying again, since that would only wait as long again, and the next sync finishes
  it. A clone, in `init`, `join` and `consolidate`, has no limit: somebody is there to stop it.
- **One sync at a time on a machine.** The others wait for a lock the system releases when the process ends, so a crash
  can't leave it locked.
- **A memory repo that was started over** doesn't delete what it lacks. The manifest has the repo's last commit; if that
  isn't in the repo's history any more, the sync compares as on a first one. Files deleted since the last sync come back
  then, and where the two sides differ, both versions are kept. If the repo is empty, the sync stops: pushing would
  bring the old history back, also what somebody wanted to be rid of.
- **A note that changes while a sync runs** is left as it is, and the next sync takes it.
- **A memory folder with no notes and no `MEMORY.md`** was deleted or made again, not emptied note by note. Its notes
  come back from the repo; they aren't deleted there.
- **A folder whose files are coming back is marked** with a file called `.memloft-restoring`, from before the first one
  until all of them are there. If the sync is cut short in between, the folder isn't empty any more, and without the
  marker the files still missing would look deleted. While it's there, a sync doesn't use the manifest for this folder:
  it brings back whatever is missing, and where the two sides differ it keeps both versions. So a note deleted in that
  short time comes back too. The same goes for `~/.claude`, `~/.copilot`, their `rules`, `instructions` and `skills` folders,
  `~/.agents/skills` and checkouts, where each of the files in them can have second versions.
- **`~/.claude`, `~/.copilot` and `~/.agents` without their `.memloft-synced`** were deleted, and maybe made again (see
  [Copilot CLI](#copilot-cli)). They are compared as on a first sync, with all the notes in `~/.claude/projects`: what
  is missing comes back, and where the two sides differ, both versions are kept. A checkout's `CLAUDE.local.md` isn't in
  them, and goes on from the last sync.
- **A missing `~/.claude/CLAUDE.md` comes back** also if every note ever synced is gone from `~/.claude`, which is how
  memloft tells a folder that has had no `.memloft-synced` yet. Otherwise the user deleted the file, and it is deleted
  everywhere; the memory repo's history still has it.
- **Missing rules and skills come back** in the same cases, and if `~/.claude/rules` or `~/.claude/skills` is gone.
  The same holds for Copilot CLI's `instructions` and `skills` folders and `~/.agents/skills`.
  Deleting every file one by one leaves that folder, and memloft never deletes it, so the two can be told apart. When
  memloft deletes the last file of a folder in one of them, it deletes that folder too, if it is empty.
- **A missing `CLAUDE.local.md` comes back.** `git clean` and a new clone take it away too, and memloft can't
  tell those from a deletion. To be rid of it everywhere, empty it, or delete it from the memory repo. If a second
  version of it from a conflict is still in the checkout, neither of those took it away, so it counts as deleted.
- **Some files are left out,** on both sides, and reported: links, names Windows can't have, names that aren't UTF-8,
  and names that differ only in upper and lower case or in how accents are stored, which would overwrite each other on
  Windows and macOS.
- **What isn't a note is reported too,** since the user could think it is backed up: a file that doesn't end in `.md`,
  in a folder inside the memory folder too, a link, a name Windows can't have, and text that is only in `MEMORY.md`.
- **A memory folder that is a link is left alone.** What it leads to can be anything, and something else manages it.
- **What is a link in the memory repo is up to git's record,** not the files in the working copy, since git for Windows
  checks a link out as a plain file. Nothing at a link, or in a folder that is one, is read, written or deleted, on any
  system. That goes for a file too whose own name differs from the link's only in upper and lower case. A sync
  leaves it out, and `consolidate` stops with an error if the agent wants to change something there.

## The semantic pass

`memloft consolidate` asks a coding agent one question for each project that has something to settle:

- **conflicts:** second versions in the memory repo, of notes, `CLAUDE.local.md`, `~/.claude/CLAUDE.md` and the user's
  rules, which get one question together, and the user's skills, which get another. With Copilot CLI on, its
  instructions and its skills get a question each too. The skills in `~/.agents/skills` get one when Copilot CLI is on
  or skills are shared. With skills shared, that question covers Claude Code's skills too, and the copy in
  `claude-code/home/skills` isn't read. The files of an agent that is off in `sync.agents` are never read, nor, with
  `sync.instructions = false`, any of the user's own files;
- **notes one side deleted and the other changed,** and those other files in the same case. Only the manifest of the
  machine that found them knows. If the agent leaves the note as it is, it stays, and memloft takes the flag off in that
  manifest: it isn't a conflict any more, and the next consolidation doesn't ask about it. If the note changed since
  the agent was shown it, the flag stays;
- **likely duplicates:** two notes of one project that share 60% of their words, in their name and description or in
  all of their text. Notes of two projects are never duplicates, since merging them would take the note away from one
  of the projects. Two notes about different machines can look alike; the agent is told to keep them apart.

The duplicate check only decides whether a project is worth a question. It misses notes that say the same thing in other
words, but the agent sees all of a project's notes once it is asked about any of them.

**Which agent is asked follows from `sync.agents`:** the first that is on and whose command is installed. That it is on
isn't enough: Claude Code is on by default, also for somebody who only has Copilot CLI and turned that on too. Claude
Code comes first because it can hold its model to a JSON Schema and keeps no session. Somebody who uses only one agent has
nothing to set, and `consolidate.agent` is for those who want the other one. memloft never
turns to another agent than the one named there, or to one that is off and isn't named: that would send the notes to a
company the user didn't choose. For the same reason, an agent that memloft supports later is only asked once
`consolidate.agent` names it: turning it on to sync its files isn't a choice to send it the notes too. With only such
agents on, `consolidate` stops and asks the user to name one.

**The agent runs without tools.** memloft puts the project's notes and, unless `sync.instructions` is `false`, the user's `CLAUDE.md` in the question, with
only the names of the other projects, and takes back a list of changes: a path, the file's new contents or its deletion,
and a reason. A question about skills, or about Copilot CLI's files, holds only the ones to settle. So a note that holds instructions, whoever wrote
them, can't make it read a file or run a command on the machine. Claude Code runs in an empty folder, without the user's
hooks and instructions (`--safe-mode`) and without a transcript, so it leaves nothing in `~/.claude` and doesn't set off
memloft's own hooks. Letting the agent edit the files itself was the alternative: it would need a shell to delete a note,
and permissions to keep it inside the folder.

**Copilot CLI needs more care,** found [by experiment](#consolidating-with-copilot-cli). It has no option for no tools, so
memloft names one that doesn't exist, denies its shell and write tools, and turns off its built-in MCP servers. It has none to leave out the user's hooks either, so the folder it runs in holds a
settings file that turns them off. And it can't hold the model to a schema: memloft puts the schema in the question,
takes the one object that fits out of the text, and otherwise asks again, three times at most. Whatever it answers, memloft
checks it the same way. It keeps the session in `~/.copilot`, and no option stops that. memloft names it `memloft consolidate`, so the user
can find it, and keeps it from being copied to the user's GitHub account (`--sync-session=off`). Moving its folder with
`COPILOT_HOME` would, but could also leave behind the user's sign-in and choice of model. memloft doesn't delete the
session either, since part of it is in a database that isn't memloft's to change.

**memloft makes the changes,** after checking each one. The agent can change or delete only files it was shown, and add only
notes to projects that are in the memory repo, the first version of a second version it was shown, and a `CLAUDE.md` if
there is none yet. It can't delete `CLAUDE.md` or `copilot-instructions.md`. If one change isn't allowed, none of that
answer is used, since half of one could delete a note without writing the one it was merged into. The files it writes
have Linux line endings, like everything in the memory repo.

**Then it opens a pull request,** from a clone of its own, so a sync can run meanwhile. memloft never merges it. It
doesn't start a second consolidation while one is open, since that would propose the same changes again.

## Notes that are true on one machine

Some notes are true on one machine only: "the build runs from the D: drive". They still sync to every machine, so a note
like that has to say which one it is about, at the start of its description:

```
---
name: build-drive
description: "Only on desktop-2: the build runs from the D: drive"
metadata:
  type: project
---
```

Claude writes this, if the user's `~/.claude/CLAUDE.md` asks for it;
[syncing.md](syncing.md#a-note-that-is-true-on-one-machine-only) has a line for that. The description is in the note's
line in `MEMORY.md`, which is loaded into every session, and that is what keeps Claude from taking the note for true
elsewhere. memloft treats it like any other note, so a rewrite that drops those words is a change like any other.
[The semantic pass](#the-semantic-pass) is told to keep them.

A `machine:` field that memloft read, showed in `MEMORY.md` and put back when it was dropped was the alternative. But
nothing wrote that field unless the user did, and putting it back meant that a sync changed notes.

## `MEMORY.md` is rebuilt, never merged

`MEMORY.md` is derived from the notes: one line per note. memloft rebuilds it from the merged notes on every sync
instead of merging the copies from each machine, so it can't conflict or drift from the notes it lists.

A line is `- [name](file.md) — description`, from the note's frontmatter, and the lines are in order of file name, so
every machine writes the same list. What Claude wrote in an index line itself isn't kept: the note's own name and
description replace it, and a line for a note that isn't there goes. Only notes directly in the memory folder get a
line: one in a folder inside it doesn't.

- **Other text in the file stays,** above the list. It isn't in any note, so dropping it would lose it. It stays on
  that machine, and `memloft status` says so. Titles don't count.
- **The file is written only if it changes,** and never half of it, since a session can read it at any moment. If Claude
  wrote to it in the meantime, the next sync does it.
- **A folder with no notes and no `MEMORY.md` doesn't get one.** A folder whose notes were all deleted keeps an empty
  one, which is how a sync tells the two apart.

## One private repo per user

Each user syncs through a git repo of their own. It is never shared with other users, and memloft refuses to set up
with a public repo or to push to one. A sync that has nothing to push doesn't check.

**Whoever can write to the repo can change what the user's agents do on every machine,** since notes, `CLAUDE.md`,
rules, skills and Copilot CLI's instructions are instructions they follow, and a sync brings them without asking.
memloft can't tell who wrote a change, so only the user, and nobody else, should have access.

### Layout

A folder per agent, then a folder per project named after its git remote:

```
memloft.json
claude-code/
  .gitattributes
  home/
    CLAUDE.md
    rules/
      <name>.md
    skills/
      <name>/
        SKILL.md
  repos/
    github.com/<owner>/<name>/
      CLAUDE.local.md
      memory/
        <note>.md
copilot-cli/
  .gitattributes
  home/
    copilot-instructions.md
    instructions/
      <name>.instructions.md
    skills/
      <name>/
        SKILL.md
shared/
  .gitattributes
  across-agents/
    <machine>.json
  home/
    skills/
      <name>/
        SKILL.md
```

`init` makes only `claude-code/`. The other two are there once something in them has synced, and
`across-agents/` while a machine [shares its skills](#sharing-skills-between-agents) and there are skills to share.

- **`memloft.json` marks the repo as memloft's** and holds the layout's version, `{"layout": 1}`. A memloft that
  doesn't know the version stops instead of guessing.
- **Notes are kept as Claude Code wrote them,** but for their line endings. memloft's own bookkeeping stays out of them.
- **Every file has Linux line endings (LF),** also when a sync writes it to a Windows machine. Claude Code writes its
  notes that way on Windows too, so Windows line endings there would leave a folder with both kinds. Two copies that
  differ only in line endings are the same: a sync leaves such a file on the machine as it is, and converts the one in
  the repo. `.gitattributes` keeps git from changing them back.
- **`MEMORY.md` is not stored,** since each machine rebuilds it from the notes.
- The folder per agent leaves room for other agents without moving anything. See [Adding to the
  layout](#adding-to-the-layout).
- **The history names the machine, not the user:** each commit's author is `machine.name` with the address
  `memloft@localhost`. So memloft works where git has no name and email set, and a host that blocks pushes showing a
  private email doesn't block it.

### Adding to the layout

The user's machines don't all update at the same time, so an older memloft syncs through a memory repo that a newer one
added to. It leaves what it doesn't know as it is: a sync doesn't change it, `memloft status` doesn't list it, and
`memloft consolidate` doesn't read it. To keep it that way:

- **A new agent gets a folder of its own** next to `claude-code/`, with its own `.gitattributes`, added in the same
  commit as the folder. Without it, git could change the line endings of the files in there.
- **An agent's name is its product's name,** in lowercase with hyphens: `claude-code` and `copilot-cli`, not their
  commands, `claude` and `copilot`. The name can't change: it is in users' `sync.agents`, and is that agent's folder in
  the memory repo. What agents share goes in `shared/`, a name no agent can have.
- **New kinds of files in a project** go in a new folder next to its `memory/`. At no depth in there may a folder be
  called `memory`, or a file `CLAUDE.local.md`: `consolidate` in 0.1.0 would take them for a project's own. So a name
  the user chooses, such as a subagent's, can't be used for a folder as it is.
- **A change that an older memloft can't ignore** raises the version in `memloft.json`. An older one then stops and says
  to update.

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

**"Private" here only means that a stranger can't read it.** A repo that a whole company can read asks a stranger to sign
in too, so memloft would accept it. Who else has access is for the user to check.

- For an SSH URL, memloft asks the same host and path over HTTPS. A host that only serves SSH, or a host alias from
  `~/.ssh/config`, can't be checked, so it is refused.
- A short SSH URL with brackets, `[<user>@<host>:<port>]:<path>`, or with a password in it is refused, since the address
  to ask can't be told from it for sure. An `ssh://` URL carries a port.
- It asks before `init`, `join` or `consolidate` changes anything, and again in the one function that pushes, about the URLs git will
  really push to. The user's git settings can make those differ from the one in memloft's settings.

## memloft's own files

memloft keeps its own files on each machine in `~/.memloft`. None of them are synced.

| Path | What |
|---|---|
| `config.toml` | the user's settings |
| `repo/` | memloft's working copy of the memory repo |
| `consolidation/` | a clone of the memory repo, there only while `memloft consolidate` runs |
| `repo.new/` | the working copy while `init` or `join` sets it up; it becomes `repo/` as the last step, so a machine with `repo/` is set up |
| `manifest.json` | what every synced file looked like at the last sync, as a hash, when that was, with which memory repo, and the repo's last commit then, which notes it flagged because one side deleted them and the other changed them, whether the user still has to be told that the memory repo was started over, and whether `~/.claude` had its `.memloft-synced` |
| `hooks.json` | what the hooks remember between events: which conflicts and which failure the user was told about, whether they still have to be told that the memory repo was started over, and how the synced files looked when nothing waited to be pushed |
| `logs/` | [what each run did](#the-log) |
| `lock`, `hooks.lock` | empty files, held while memloft syncs and while it changes `hooks.json` |

Settings are read in three layers, and a later one wins: the defaults that ship in the package, `config.toml`, then
environment variables (`MEMLOFT_<TABLE>_<KEY>`).

memloft looks for the agents' files only in `~/.claude`, `~/.copilot` and `~/.agents`. If `CLAUDE_CONFIG_DIR` or
`COPILOT_HOME` points an agent elsewhere, memloft warns that it doesn't support that yet.

### The log

Most of memloft's work happens in hooks that nobody watches, so every run leaves a log. What is in it, and how many are
kept, is in [cli.md](cli.md#the-log).

**A file for each run.** Hooks run side by side, one for each session of each agent, and Python's `logging` doesn't support
two processes that write to one file.

**Never the text of a note.** The notes are private, and a log is made to be sent with a bug report. So memloft logs which
file changed and not what changed in it, and which program ran, with its arguments, and not what it was given on standard
input or in its environment, or what it printed. Only the error of a git or gh command that failed is in it. An agent's own
words can quote a note. They are shown to the user when a consolidation fails, and the log has `***` in their place. The
same stands for what signs in to a host in a URL. One formatter does that for every line, also in a traceback
(`src/memloft/log.py`).

## It syncs from the agents' hooks

memloft runs from Claude Code's hooks, and from [Copilot CLI's](#copilot-clis-hooks) if that is on. There is no daemon or background service to install or keep running.
memloft gives each hook 60 seconds, in both agents. A sync that is cut off loses nothing: the next one finishes it.

**Push after every turn.** A turn is one message from the user and everything Claude does until it finishes replying.
When it ends (the `Stop` hook), memloft checks for changes to the files it syncs. If there are any, it makes one
commit and pushes it; if not, it uses no network. Pushing on every write (`PostToolUse`) was the alternative, but it
makes many small commits, can push half-finished edits, and misses notes Claude writes through its shell tool. Changes
from a turn that never reached its end are still on disk, and the next sync pushes them.

**Pull when a session starts, resumes or has been compacted.** The `SessionStart` hook fires for all three.

**Not when the user sends a message** (`UserPromptSubmit`). Every message would wait for memloft to start, about 0.6
seconds on one Windows computer even with nothing to pull, and memloft would have to keep track of what each open
session was told. Without it, an open session learns of another machine's notes when it is compacted, resumed or
restarted.

**The check after a turn has to be quick.** Working out what waits to sync starts git for every folder sessions ran in,
which can take seconds on Windows. So memloft first compares the sizes and times of the synced files with how they were
when nothing waited, which takes milliseconds, and looks further only if they differ. It doesn't look at the files in
checkouts here, since finding the checkouts is the slow part: a change to `CLAUDE.local.md` goes with the next push or
pull.

**Telling Claude what arrived.** Some versions of Claude Code load `MEMORY.md` [before the `SessionStart` hook is
done](#1-hook-order), so the hook's answer names what its own pull brought in. It names the files and doesn't repeat
what is in them: at most 50 of each kind, and only those in the session's project and in the folders that agent reads. A file outside a project is named by its full
path, not with `~`: Copilot CLI's model once took `~` for `C:\Users\Public`. A push can bring notes in too, but nothing can be said then: an answer to `Stop` would make Claude go
on working. An open session finds those, and what another session pulled, in `MEMORY.md` [at its next
compaction](#2-compaction). Skills aren't named, since [a session sees those](#7-skills-that-arrive-in-a-session) by
itself.

**The hooks call `memloft` by name,** not by its full path: the line means the same in sh, Git Bash and PowerShell, and
it keeps working when an update moves the program.

### Copilot CLI's hooks

Copilot CLI reads every `.json` file in `~/.copilot/hooks`, so memloft has its own there, `memloft.json`, and doesn't
change one of the user's. The events are the same two, under Claude Code's names: only then does Copilot CLI [say which
event it is](#2-what-a-hook-gets-and-can-say).

- **What arrived is named, skills too,** since Copilot CLI has [read all its files](#1-instructions-skills-and-the-first-hook)
  before the hook is done.
- **The user hears of errors and conflicts through the model.** A hook's answer has no field that Copilot CLI shows to
  the user, so memloft asks the model to tell them when a session starts.
  The model can leave it out, so memloft doesn't take it as said: every session that starts says a conflict again,
  until Claude Code or `memloft sync` has shown it, and an error for as long as the sync fails.
- **Nothing is said after a turn.** An answer could make Copilot CLI go on working. The next session that starts says it.
- **Nothing is pulled when a session is compacted,** since Copilot CLI has no event for after that.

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
| 7. Does a session see a skill that arrives? | Yes, if `~/.claude/skills` was there when it started (2.1.325) | Not checked | Not checked |
| 8. Which files in `~/.claude/rules` are loaded? | Every `.md` file, in folders too (2.1.325) | Not checked | Not checked |
| 9. What shows that notes are in the user's account? | Records of each move (2.1.353) | Not checked | Not checked |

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

So a field of memloft's own would survive Claude's rewrites, but not always in the same shape, and it could be lost. That
is why memloft keeps nothing of its own in a note, and reads only `name` and `description`, which Claude Code needs
too. It leaves `originSessionId` and `modified` out when it compares two copies of a note, or every write would look
like a conflict. The model's part is behavior from four samples, not a guarantee.

### 7. Skills that arrive in a session

A session sees a skill that was added while it runs, if `~/.claude/skills` existed when the session started. If the folder
didn't exist, the session doesn't see any skill added later, not even one that its own `SessionStart` hook added.

Checked on Windows (2.1.325) in print mode, with two messages to one session and a skill added in between. The first line
Claude Code writes for each message lists the skills it knows, also when it isn't signed in:

| When the session started | Added by the hook | Added between the messages |
|---|---|---|
| `skills` held one skill | listed at the second message | listed at the second message |
| there was no `skills` folder | never listed | never listed |

[Claude Code's docs](https://code.claude.com/docs/en/skills) say that it watches the skill folders and takes up changes in
the current session. They don't mention a folder that is missing at the start. So on a machine that had no skills, the
sessions that were open when the first ones arrived have to be started again.

### 8. Which rules are loaded

Checked on Windows (2.1.325) in print mode, with a config folder made for it (`CLAUDE_CONFIG_DIR`). The transcript lists
each file loaded when the session starts:

| In `rules/` | Loaded |
|---|---|
| `style.md`, `deep/er/x.md`, `.hidden/h.md`, `MEMORY.md` | yes |
| `style.conflict-1f0c5a7e9b21.md`, the second version of a conflict | yes |
| a file in a folder that is a junction | yes |
| `note.txt`, `up.MD` | no |
| a rule with `paths:` in its frontmatter | not at the start |

[Claude Code's docs](https://code.claude.com/docs/en/memory) say that a rule with `paths:` is loaded once Claude works
on a file that matches. Whether an open session sees a rule that changes wasn't checked, so memloft's hooks name the
rules that arrived, as they do for `CLAUDE.md`.

### 9. Notes in the user's account

Seen on Windows (2.1.353), in the records of two projects whose notes went to the account and came back. Claude Code's
docs don't mention the feature, and the choice itself seems to be saved in the account: no local setting for it was found.

- Each memory folder that was moved has a folder in `~/.claude/.cloud-memory-backups`, named with a hash. In it,
  `record-1/record.json`, `record-2/record.json` and so on say what happened, in order.
- A record's `folder` is the memory folder, `projects/<folder>/memory`, in lowercase on Windows. Its `state` was `moved`,
  then `restoring`, then `restored`.
- `moved` was written before the move was finished, and `restoring` before the notes came back.

So memloft takes a folder's notes to be in the account if its record with the highest number says `moved` or
`restoring`. If it can't read a record or doesn't know the state, it takes the notes to be local. Guessing the other way
could stop a project's sync for good over a format that changed.

Not checked: whether a project that had no notes when the user turned cloud memory on gets a record. If it doesn't,
memloft can't tell.

## How Copilot CLI behaves

Checked by experiment too, with GitHub Copilot CLI 1.0.112 on Windows 11, in print mode (`copilot -p`). macOS, Linux and
interactive sessions weren't checked.

| Question | Windows |
|---|---|
| 1. Are instructions and skills read before the `sessionStart` hook is done? | Yes |
| 2. Can the hook tell the model something? | Yes, in Copilot CLI's own format |
| 3. Which files does it load? | See below |

**How:** Copilot CLI ran with a home folder made for the test, in offline mode, with a model on the same computer. A
small proxy in between logged every request with its time, so it shows what reached the model and when. Each file held a
word of its own to look for.

### 1. Instructions, skills and the first hook

The `sessionStart` hook waited 4 seconds, then changed the instructions and a skill, and added others. The first request
went out 0.2 seconds after the hook was done. It had the old text of every file that was changed, and nothing of those
that were added. A session continued with `--continue` did the same. The next new session had the new text of the
instructions.

So the session waits for the hook, but has read its files by then. What a sync brings in at the start of a session is
loaded by the next one, unless the hook tells the model about it.

Not checked: whether an open session takes up a file that changes later.

### 2. What a hook gets and can say

| The hook's event name | What it gets on standard input | Its answer that was tried | Reached the model |
|---|---|---|---|
| `sessionStart` | `sessionId`, `cwd`, `source` | `{"additionalContext": "..."}` | yes |
| `SessionStart`, as Claude Code has it | `hook_event_name`, `session_id`, `cwd`, `source` | `{"hookSpecificOutput": {"additionalContext": "..."}}` | no |
| `SessionStart` | the same | `{"additionalContext": "..."}` | yes |

- Only the second form says which event it is.
- `source` was `new` for a new session and `resume` for a continued one.
- `agentStop`, or `Stop`, ran after the turn.
- The model passed on a message for the user when the hook's answer asked it to, before its own answer. It didn't when
  the user had asked for a single word.
- The hook for a new message ran while the one for the start of the session was still waiting.

[Copilot CLI's docs](https://docs.github.com/en/copilot/reference/hooks-configuration) name no event for a session that
was compacted, only one for before (`preCompact`), whose answer isn't used. They give a hook 30 seconds unless it has a
`timeoutSec` (memloft sets 60), and say that Copilot CLI goes on without one that fails or takes too long, and that it reads hooks when it
starts.

### 3. Which files are loaded

| In `~/.copilot`, unless it says otherwise | Loaded |
|---|---|
| `copilot-instructions.md` | yes |
| `instructions/a.instructions.md`, `instructions/deep/b.instructions.md` | yes |
| `skills/<name>/SKILL.md`, `~/.agents/skills/<name>/SKILL.md` | its name and description |
| `copilot-instructions.conflict-0123456789ab.md` | no |
| `instructions/a.instructions.conflict-0123456789ab.md` | no |
| `instructions/a.conflict-0123456789ab.instructions.md` | yes |
| `skills/<name>/SKILL.conflict-0123456789ab.md` | no |
| `~/.claude/skills/<name>/SKILL.md` | no |

So the name memloft gives a second version, with `.conflict-` right before `.md`, keeps it out of Copilot CLI's sessions.

`COPILOT_HOME` moves the instructions, the skills and the hooks that are in `~/.copilot`.

### Consolidating with Copilot CLI

Checked the same way, with GitHub Copilot CLI 1.0.112 on Windows 11 and a local model: what `memloft consolidate` needs
to ask it a question.

| Question | Answer |
|---|---|
| Can a question be longer than a command line? | Yes, on standard input: 112,000 characters arrived whole |
| Can it run without tools? | Yes, with `--available-tools=none`, though no tool is called that. An empty value, and `--excluded-tools=*`, left all 19 |
| Without the user's instructions? | Yes, with `--no-custom-instructions` |
| Without the user's hooks? | Yes, with `disableAllHooks` in `.github/copilot/settings.json` in the folder it runs in, but only with `--trust-folder` too, which isn't saved |
| Without the user's MCP servers? | They start, but with `--available-tools=none` their tools don't reach the model |
| Without leaving anything? | No: the question is in `session-state/` and in `session-store.db`, under `~/.copilot` |
| Is the answer usable? | 15 of 18 were JSON memloft would take. The other three had text around the JSON, or none at all |

The 18 were six each of a conflict in the instructions, one in a skill, and a project with a conflict and duplicates. A
hosted model wasn't tried, nor was a Copilot subscription.
