# Using fewer tokens: compact mode and the command line

Almond has 81 tools. Describing them all takes about 30,000 tokens (estimated at four characters a token). Some AI
apps, Claude Code among them, load tool descriptions only when needed. Many load them all, in every conversation.
For those there are two lighter ways to use Almond. Both run the same tools; neither is on unless you choose it.

| | Tokens at the start | Works with |
| --- | --- | --- |
| Normal | about 30,000 | any MCP app |
| Compact mode | about 4,000 to 5,000 | any MCP app |
| Command line | about 1,000 | AIs that can run commands on the computer where Rhino is open |

## Compact mode

Register the server with two more arguments:

```json
"Almond": { "command": "uvx", "args": ["almond-mcp", "serve", "--compact"] }
```

or set the environment variable `ALMOND_TOOL_MODE=compact`. Restart the AI app afterwards.

The app then sees the twelve most used tools and three that reach all the others:

- `find_tools` finds a tool from a plain request, or gives a tool's full instructions.
- `run_read_only_tool` runs a tool that only looks things up. It refuses any other.
- `run_editing_tool` runs any tool, including ones that change Rhino, saved data or files.

Allow the first two without asking if your app offers that, and keep the question for the third. Inside
`run_editing_tool` the app cannot tell one tool from another, so allowing it allows every Almond change.

Tool names that 0.9 merged away ([tool-surface-audit.md](tool-surface-audit.md)) are in no list or search, but
both run tools, `find_tools` by name and the command line below still accept them.

Both run tools also take a list of arguments, to run a tool up to 50 times in one step (placing 30 chairs, say).
A list stops at the first failure and reports what was already done.

## Command line

```text
almond-mcp tools <what you want to do>   find a tool; alone, the whole menu
almond-mcp describe <tool>               a tool's arguments and instructions
almond-mcp read <tool> name=value ...    run a tool that only looks things up
almond-mcp edit <tool> name=value ...    run any tool
almond-mcp guide                         how the tools work together
almond-mcp background status|stop        the Almond process behind these commands
```

Without an installed copy, put `uvx` in front: `uvx almond-mcp tools`.

```powershell
almond-mcp read search_generated_assets query=chair --pick "assets.*.asset_id"
```

```powershell
almond-mcp edit execute_rhino_script script=@build.cs
```

- **Values.** Lists are `a,b,c`. `name=@file` uses a file's contents (`@@` for a value that starts with @).
  For nested arguments use `--json @args.json`, or `--json -` for standard input; a JSON list runs the tool once
  per item.
- **Results** are JSON. One longer than 8,000 characters is saved to a file and only its start is printed:
  `--pick` prints one part, `--out` chooses the file, `--full` prints everything.
- **Exit codes:** 0 done, 1 the tool reported a problem, 2 wrong arguments, 3 Almond could not be reached.

To point an AI at it, add this to its instructions file (`AGENTS.md`, `CLAUDE.md`) and remove the Almond MCP server
from that AI, or it pays for both:

> For Rhino, furniture, drawings, structure and daylight, use Almond from the terminal: start with
> `uvx almond-mcp tools`.

`read` and `edit` are separate so that an AI can be allowed to run every command starting with `almond-mcp read`
without asking. `read` does not change the model, but its `--out` option writes a file.

### The background process

Loading Almond takes about 10 seconds, so the first command starts one Almond in the background and the next ones
reuse it (under a second each). It also keeps long simulations going between commands. It closes after 30 minutes
without a command (`ALMOND_IDLE_MINUTES` changes that) and restarts by itself after an update.

It listens on this computer only (127.0.0.1) and answers only requests carrying the token it writes to
`tools-server.json` in Almond's data folder, which is removed when it closes. Its log is `tools-server.log` there.
