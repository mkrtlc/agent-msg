# agent-msg

[![test](https://github.com/mkrtlc/agent-msg/actions/workflows/test.yml/badge.svg)](https://github.com/mkrtlc/agent-msg/actions/workflows/test.yml)

Let your open Claude Code and Codex sessions talk to each other, across profiles.

Claude Code sessions can already message each other, but only inside one profile. If you keep separate accounts with `CLAUDE_CONFIG_DIR` (`~/.claude`, `~/.claude-work`, ...), or run Codex next to Claude, those sessions cannot see one another. `agent-msg` is one small command, plus a skill that teaches agents to use it.

```text
$ agent-msg list
ADDRESS               STATUS  NAME                       FOLDER
claude:1af3d54f       busy    website (this session)     ~/code/website
claude-work:5ba796b8  idle    api                        ~/code/api
codex:eb48333b        live    Review the database schema ~/code/api

$ agent-msg send claude-work:5ba796b8 "Which port does the staging API use?"
c505abe0 -> claude-work:5ba796b8 (api)
delivered: the other agent has it
```

The answer arrives in the first session as a new message, and wakes it if it is idle.

## Install

You need Python 3.9 or later, and macOS or Linux. There are no other dependencies.

```sh
git clone https://github.com/mkrtlc/agent-msg.git
cd agent-msg
./install.sh
```

This links the command into `~/.local/bin`, and the skill into `~/.claude*/skills` and `~/.codex*/skills`. It never overwrites a file and never touches your settings. Keep the folder where it is, because the links point to it. Restart open sessions so they load the skill.

To update, run `git pull`. To remove the links, run `./install.sh --uninstall`.

## Use

Ask in your own words, in any session:

> Ask the api session in claude-work which port staging uses.

> Tell Codex what you changed in the schema, and ask it to look for problems.

Or use the command yourself:

| Command | What it does |
| --- | --- |
| `agent-msg list` | Shows every live session you can message. `--json` for scripts |
| `agent-msg send TARGET "text"` | Starts a conversation. `TARGET` is an address or an exact name |
| `agent-msg reply ID "text"` | Answers a message. Only the session that received it can |
| `agent-msg status ID` | Says whether a message was delivered, held or not read yet |
| `agent-msg log [ID]` | Shows past messages, or one conversation |
| `agent-msg whoami` | Shows this session's address |
| `agent-msg doctor` | Shows how each profile treats incoming messages |

Pass `-` as the text to read it from stdin.

## Sessions in bypass mode

Claude Code holds a message from `agent-msg` when the receiving session runs with permission prompts turned off. It shows the text on screen and waits for you. `agent-msg` reports this as `held` and does not work around it.

You have three choices:

1. **Approve each message** on the receiving screen. This is the default.
2. **Open one session to messages**, when you start it:

   ```sh
   claude --settings '{"crossSessionInbound":"accept"}'
   ```

3. **Open every session of a profile**: add `"crossSessionInbound": "accept"` to that profile's `settings.json`.

With 2 and 3, a bypass-mode session acts on messages without asking you. Any program running under your user account can send one, so choose them deliberately.

Sessions in the other permission modes receive messages without this step. In the default mode, Claude asks before it runs `agent-msg` itself. To allow it, add `"Bash(agent-msg *)"` to `permissions.allow`.

Codex has no such step. A message to a Codex session always runs as its next turn.

## How it works

```mermaid
flowchart LR
  A["Any agent<br/>or your shell"] -->|send / reply| M(["agent-msg"])
  M -->|inbox socket| C1["claude"]
  M -->|inbox socket| C2["claude-work"]
  M -->|codex queue| X["codex"]
  M --- L[("local log")]
```

- **Finding sessions.** Each Claude Code profile records its live sessions in its own `sessions` folder. Codex holds a lock file for each live thread. `agent-msg` reads them all.
- **Delivering.** Claude Code gives each session an [inbox socket](https://code.claude.com/docs/en/cross-session-messaging#the-sessions-inbox-socket) that scripts can post to. Codex has [`codex queue`](https://developers.openai.com/codex/cli/reference).
- **Confirming.** "Delivered" is read from the receiving session's own transcript. It is not assumed.

Nothing runs in the background, and `agent-msg` makes no network connections. What an agent reads still goes to its model provider, as with anything else in its session.

## Safeguards

- **Labels.** Every message says which session it came from, that the user did not type it, and that it approves nothing.
- **Turn limit.** A conversation stops after 6 turns. Change this with `AGENT_MSG_MAX_TURNS`.
- **Rate limit.** Two sessions can exchange at most 20 messages in 10 minutes, so agents cannot loop by starting new conversations.
- **Log.** Full message texts are kept in `~/.local/state/agent-msg/log.jsonl`, readable only by you. Delete the file whenever you like.

These stop accidents. They are not a security boundary: any process under your user account can already reach these sessions.

## Limits

- It works between sessions on one computer.
- A new Codex session appears in the list after its first prompt.
- `codex exec` runs are not listed, because they do not read the queue.
- A Codex sandbox can block the sockets and the log. It was tested with the sandbox off.
- The session files and the Codex database are internal formats and may change. Tested on macOS with Claude Code 2.1.358 and Codex 0.179.0.

## Test

```sh
python3 -m unittest discover -s tests
```

The tests use fake sessions in a temporary folder and never contact a real one.

## License

[MIT](LICENSE)
