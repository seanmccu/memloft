# Changelog

## Unreleased

- Features
  - Notes in folders inside a project's `memory` folder now sync too, at any depth, and `memloft status` reports what in them can't be synced ([#222](https://github.com/seanmccu/memloft/pull/222))
- Bugfixes
  - A memory folder that two projects' checkouts share, such as one named after `my-app` and `my_app`, is left alone instead of moving between the projects ([#217](https://github.com/seanmccu/memloft/pull/217))
  - `memloft consolidate` can settle a second version whose first was deleted, for rules, skills, `CLAUDE.local.md` and Copilot CLI's files ([#214](https://github.com/seanmccu/memloft/pull/214))
  - On Windows, a hook or `memloft sync` no longer fails when another memloft has `hooks.json` open for a moment ([#218](https://github.com/seanmccu/memloft/pull/218))
  - `memloft consolidate` stops an agent that runs past its time limit on Windows, and everything the agent started ([#216](https://github.com/seanmccu/memloft/pull/216))
  - Turning on the sharing of skills no longer deletes a skill that was removed from `~/.agents/skills` while sharing was off ([#219](https://github.com/seanmccu/memloft/pull/219))
  - A file whose name isn't UTF-8 is left out of the sync and reported, instead of stopping every sync from then on ([#220](https://github.com/seanmccu/memloft/pull/220))
  - `memloft init`, `memloft join` and `memloft consolidate` no longer fail in a folder whose `.git` isn't a git file ([#213](https://github.com/seanmccu/memloft/pull/213))

## 0.3.0 - 2026-12-27

- Features
  - Every command and every hook leaves a log in `~/.memloft/logs`, without the text of your notes, and `--verbose` or `MEMLOFT_DEBUG=1` shows it as it happens ([#172](https://github.com/seanmccu/memloft/pull/172))
- Bugfixes
  - The error for a memory repo that is empty again says how to keep the notes that only it had ([#204](https://github.com/seanmccu/memloft/pull/204))
  - Deleting `~/.claude` no longer deletes its files on other machines once there is a new note ([#199](https://github.com/seanmccu/memloft/pull/199))
  - A note that arrived before a push failed no longer becomes a conflict later ([#197](https://github.com/seanmccu/memloft/pull/197))
  - A file whose lines end in CR CR LF no longer gets a conflict nobody caused ([#197](https://github.com/seanmccu/memloft/pull/197))
  - A sync that keeps failing for one reason is shown once, however long each try took ([#196](https://github.com/seanmccu/memloft/pull/196))
  - On Python 3.12 and 3.13, a folder memloft may not read no longer stops every command ([#196](https://github.com/seanmccu/memloft/pull/196))
  - `memloft init` and `memloft join` take a settings file that starts with a byte order mark ([#196](https://github.com/seanmccu/memloft/pull/196))
  - An error that has no text is shown by its name ([#196](https://github.com/seanmccu/memloft/pull/196))
  - `memloft consolidate` changes no note the agent wasn't shown, however its path is written ([#195](https://github.com/seanmccu/memloft/pull/195))
  - `memloft consolidate` refuses a rename only in case or accents, which could delete the note ([#195](https://github.com/seanmccu/memloft/pull/195))
  - A link in the memory repo is left alone everywhere, also a folder that is one, and on Windows ([#194](https://github.com/seanmccu/memloft/pull/194), [#203](https://github.com/seanmccu/memloft/pull/203))
  - `memloft init` and `memloft join` refuse a short SSH URL that has a password or `[ ]` in it ([#194](https://github.com/seanmccu/memloft/pull/194))

## 0.2.0 - 2026-12-21

- Features
  - `memloft init` and `memloft join` save `sync.agents` and `sync.across_agents`, so that later defaults don't change what a machine syncs ([#140](https://github.com/seanmccu/memloft/pull/140))
  - `memloft init` and `memloft join` ask whether to share skills between agents, and `join` also when your other machines do, or take it from `--across-agents skills` or `--across-agents none` ([#129](https://github.com/seanmccu/memloft/pull/129), [#140](https://github.com/seanmccu/memloft/pull/140), [#142](https://github.com/seanmccu/memloft/pull/142))
  - `sync.across_agents = ["skills"]` keeps Claude Code's skills the same as those in `~/.agents/skills`, which nearly every other agent reads ([#128](https://github.com/seanmccu/memloft/pull/128))
  - `memloft consolidate` can ask Copilot CLI, and does if you sync it and don't have Claude Code ([#126](https://github.com/seanmccu/memloft/pull/126))
  - `memloft consolidate` also settles conflicts in Copilot CLI's instructions and skills ([#122](https://github.com/seanmccu/memloft/pull/122))
  - Syncs GitHub Copilot CLI's instructions and skills, if you turn it on ([#120](https://github.com/seanmccu/memloft/pull/120))
  - `memloft init` and `memloft join` ask which other agents to sync, or take them from `--agents` ([#123](https://github.com/seanmccu/memloft/pull/123), [#142](https://github.com/seanmccu/memloft/pull/142))
  - Copilot CLI's own hooks run memloft too, once `memloft hooks install` has added them ([#121](https://github.com/seanmccu/memloft/pull/121))
- Bugfixes
  - A memory repo that doesn't answer no longer holds up each session for a minute: memloft stops a fetch or push after 20 seconds ([#163](https://github.com/seanmccu/memloft/pull/163))
  - The hook names your own files to the agent by their full path, not with `~`, which a model can take for another folder ([#166](https://github.com/seanmccu/memloft/pull/166))

## 0.1.0 - 2026-12-19

- Features
  - Syncs each project's notes between your machines, through a private git repo of your own ([#38](https://github.com/seanmccu/memloft/pull/38), [#47](https://github.com/seanmccu/memloft/pull/47))
  - `memloft init` sets up the first machine, and `memloft join` adds another ([#36](https://github.com/seanmccu/memloft/pull/36))
  - `memloft sync` syncs now, and `status` and `diff` show what a sync would do ([#47](https://github.com/seanmccu/memloft/pull/47))
  - Syncs by itself when a Claude Code session starts and after each turn ([#48](https://github.com/seanmccu/memloft/pull/48), [#75](https://github.com/seanmccu/memloft/pull/75))
  - Keeps both versions when two machines changed the same file ([#38](https://github.com/seanmccu/memloft/pull/38))
  - `memloft consolidate` has Claude Code settle conflicts and duplicates, as a pull request ([#46](https://github.com/seanmccu/memloft/pull/46), [#67](https://github.com/seanmccu/memloft/pull/67))
  - Syncs your `~/.claude/CLAUDE.md` ([#41](https://github.com/seanmccu/memloft/pull/41), [#47](https://github.com/seanmccu/memloft/pull/47))
  - Syncs your rules ([#71](https://github.com/seanmccu/memloft/pull/71))
  - Syncs your skills that are only a `SKILL.md` ([#66](https://github.com/seanmccu/memloft/pull/66))
  - Syncs each project's `CLAUDE.local.md` ([#43](https://github.com/seanmccu/memloft/pull/43), [#49](https://github.com/seanmccu/memloft/pull/49))
  - `sync.instructions` turns syncing of `CLAUDE.md`, rules and skills off ([#70](https://github.com/seanmccu/memloft/pull/70), [#71](https://github.com/seanmccu/memloft/pull/71))
  - Refuses a memory repo that is public, or that it can't tell is private ([#36](https://github.com/seanmccu/memloft/pull/36))
  - `memloft status` names the files it leaves out, and why ([#65](https://github.com/seanmccu/memloft/pull/65), [#100](https://github.com/seanmccu/memloft/pull/100))
  - Warns when Claude Code keeps a project's notes in your Claude account ([#92](https://github.com/seanmccu/memloft/pull/92))
  - Deletes nothing when the memory repo was started over ([#101](https://github.com/seanmccu/memloft/pull/101))
  - `memloft config` shows every setting and where its value came from ([#34](https://github.com/seanmccu/memloft/pull/34))
  - Shows in a terminal what a command is doing ([#90](https://github.com/seanmccu/memloft/pull/90))
