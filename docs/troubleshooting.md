# Troubleshooting

Start with these. They change nothing:

```sh
memloft status          # what is synced, what isn't and why, what waits, and conflicts
memloft hooks status    # whether automatic sync is on
memloft config          # the settings, and where each one came from
```

Then run `memloft sync`. If it fails, it says why.

## Nothing syncs by itself

- **The hooks aren't installed:** `memloft hooks status` says so. Run `memloft hooks install`.
- **An agent can't find memloft:** the hooks run the `memloft` command, so it has to be on your PATH. Run
  `uv tool update-shell`, then restart your terminal, the Claude app and Copilot CLI.
- **The sync fails:** Claude Code shows the reason when a session starts, and once after a turn. Copilot CLI can't show
  it, so memloft asks its model to tell you when a session starts. `memloft sync` shows it again. If the memory
  repo doesn't answer within 20 seconds, memloft stops trying, and tries again at the next sync. A fetch, a push and the
  check that the repo is private have 20 seconds each, and the agent stops waiting for memloft after 60.
- **To see what a hook did,** look in `~/.memloft/logs`: each run leaves a file there with `hooks-run` in its name. It has
  the git commands it ran and why a sync failed. With no such file from today, the agent isn't running the hooks. See
  [cli.md](cli.md#the-log).
- **`CLAUDE_CONFIG_DIR` or `COPILOT_HOME` is set:** memloft only looks in `~/.claude`, `~/.copilot` and
  `~/.agents`, and warns you. It doesn't sync what is in another folder.
- **Copilot CLI's files don't sync:** add it to `sync.agents`, then run `memloft sync` and `memloft hooks install`.
  memloft also leaves it alone on a machine without a `~/.copilot` folder, and when `sync.instructions` is `false`. See
  [syncing.md](syncing.md#github-copilot-cli).
- **Skills don't match between agents or machines:** [sharing](multiple-agents.md#sharing-skills) is off, or off on one of
  your machines. `memloft status` warns about the second. A skill with other files than its `SKILL.md` is never
  copied.
- **The session was open all along:** an open session gets other machines' notes when it is compacted or resumed.

## Git can't sign in

memloft never stops to ask for a password or a passphrase, since nobody would see the question. So git has to reach the
repo without one:

```sh
git ls-remote <repo-url>
```

Run it twice. If the second one still asks:

- **HTTPS on GitHub:** run `gh auth login`, then `gh auth setup-git`.
- **SSH with a passphrase on your key:** add the key to your SSH agent with `ssh-add`.

## "memloft can't tell whether the memory repo is private"

Before every push, memloft asks the host for the repo over HTTPS, without signing in. Only the answer "sign in first"
counts as private. It can't get that answer if:

- you are offline, or a proxy answers instead of the host;
- the host serves git only over SSH;
- the URL has a host alias from your `~/.ssh/config`. Use the host's real name.

If it says that the repo **is public,** make it private. Assume that others have read what was in it.

## A project isn't synced

`memloft status` lists it under "Not synced", with one of these reasons:

| Reason | What to do |
|---|---|
| its checkout has no git remote that another machine could match | add a remote. If it has several, one has to be called `origin` |
| two projects' checkouts share it, such as one for `my-app` and one for `my_app` | rename one checkout, so their memory folders differ. Its notes stay on this machine until then, and notes already in the memory repo under both projects stay there until you delete them |
| nothing in it says which checkout it belongs to | start a Claude Code session in the checkout, or add the folder around it to [`checkouts.folders`](cli.md#settings) |
| its checkout was deleted or moved | nothing, if you deleted it. If you moved it, start a session in its new place |
| it is a worktree, or it is inside a checkout | nothing: it uses the main checkout's notes |
| its git remote has a name in it that Windows doesn't allow | rename the repo |
| Claude Code keeps its notes in your Claude account | [see below](#claude-code-keeps-your-notes-in-your-claude-account) |

If it isn't in either list, Claude Code hasn't been used in it on this machine yet. Start a session in it, or add the
folder around it to `checkouts.folders`.

## Claude Code keeps your notes in your Claude account

Claude Code can keep notes in your Claude account instead of in files ("cloud memory for local sessions"), and then
memloft can't see them. It leaves such a project's notes alone, on this machine and in the memory repo, and warns you at
every sync and when a session starts. The rest still syncs.

To sync the notes again, turn cloud memory off with `/memory` in a terminal, or in Settings on claude.ai. Claude Code
puts a project's notes back the next time you use it, and the next sync goes on from there. memloft knows this from
records Claude Code leaves when it moves notes away, so it may not notice a project that had no notes yet.

## A conflict waits

Nothing is lost, and everything else still syncs. Settle it [by hand](syncing.md#conflicts), or with
[`memloft consolidate`](consolidating.md).

If `memloft consolidate` finds nothing to settle though a machine reports a conflict, run it on that machine: when one
side deleted a note and the other changed it, only the machine that noticed knows about it.

## A machine was away a long time

Update memloft on it, and use it as usual. The next sync compares each file with how it was when this machine last
synced, however long ago that is:

- what changed or was deleted elsewhere is changed or deleted here;
- what changed only here goes to the other machines;
- what changed on both sides is a conflict, and both versions are kept.

To see it first, run `memloft diff`.

**A project may be listed as "nothing in it says which checkout it belongs to".** Claude Code deletes old transcripts,
after 30 days by default, and memloft finds a project's folder through them. Start a session in the project, or add the
folder around it to [`checkouts.folders`](cli.md#settings).

**"update memloft"** in an error means that a newer memloft changed how the memory repo is laid out. Run
`uv tool upgrade memloft`.

**"git fetch got no answer within 20 seconds"**, or the same with `push`, means that memloft stopped waiting for the
memory repo, so that a session doesn't wait for it. Nothing is lost, and the next sync tries again. If it keeps
happening, run `git ls-remote <repo-url>` and see how long it takes: a VPN, a proxy or a firewall is a common cause.
`init`, `join` and `consolidate` have no such limit while they clone: stop them with Ctrl-C.

## A machine is lost or was reinstalled

Set it up again with `memloft join <repo-url>`, as in the [README](../README.md#every-other-machine). It gets
your instructions, rules and skills at once. A project's notes come once memloft knows the project on this machine: start
a session in it, or add the folder your clones are in to [`checkouts.folders`](cli.md#settings), and run `memloft sync`.

If it was stolen, take away its access to your git host too: its SSH key, its tokens and its sessions.

## A note is gone or has the wrong text

Every version that was synced is in the memory repo's history. On GitHub, open the repo, then the project's folder,
`claude-code/repos/<host>/<owner>/<name>/memory`, and choose History. Copy the text you want back into the note in
`~/.claude/projects/<folder>/memory` on any machine, and run `memloft sync`. `memloft status` names the folder.

A project's `CLAUDE.local.md` is next to that `memory` folder. Your `CLAUDE.md`, rules and skills are under
`claude-code/home`, and the files in `~/.copilot` under `copilot-cli/home`. The skills in `~/.agents/skills` are under
`shared/home/skills`, and so are Claude Code's if you [share them](multiple-agents.md#sharing-skills).

Don't edit the files in `~/.memloft/repo`: that is memloft's own copy, and the next sync drops what you change there.

## Starting the memory repo over

A secret you delete from a note is still in the memory repo's history. Change the secret first, since somebody could
have seen it. Then, to be rid of the history:

1. Take the secret out of the note, and run `memloft sync` on every machine. A machine you leave out brings the old note
   back.
2. Delete the memory repo, and create an empty private one at the same URL.
3. On one machine, rename the folder `~/.memloft/repo` to `repo.old`, and run `memloft init <repo-url>`.

The other machines go on by themselves. Their next sync says that the repo was started over, and deletes nothing: a note
that only one side has ends up on both.

**What was only in the memory repo isn't in the new one,** such as the notes of a project that you used only on a machine
you no longer have. It is still in `repo.old`, in the [same folders](#a-note-is-gone-or-has-the-wrong-text) as in the
memory repo. Compare the projects under `claude-code/repos` there with those in the new memory repo. To keep the notes of
one that is missing, start a session in the project, copy them into its `memory` folder, and run `memloft sync`.

**The old history is still on your machines.** Delete `repo.old` once you have what you need from it. On every other
machine, git keeps it in `~/.memloft/repo` for a while: to be rid of it there too, delete that folder after the new repo
is set up, and run `memloft join <repo-url>`.

## Asking for help

Open an issue, with the log of the command that failed: its last line says where that is. For a hook, it is the newest file
with `hooks-run` in its name in `~/.memloft/logs`. [CONTRIBUTING.md](../CONTRIBUTING.md) says what else to put in it, and
what to leave out.
